"""Core pieces for podcasts (ADR 0032): Director quiet mode, audio focus and scene events."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

from familiar.audio_focus import AudioFocus
from familiar.cli import _Runtime
from familiar.crew import Crew
from familiar.director import Director
from familiar.interfaces import GameEvent, LLMChunk, SceneContext, SceneTopic
from test_crew_banter import chat
from test_crew_conversation import consume, conversation


def event(kind, priority="notable", **data):
    return GameEvent(
        kind, priority, {"summary": kind, "companion_service": True, **data}, datetime.now(UTC)
    )


def test_quiet_drops_non_critical_events_and_keeps_critical():
    reason = {"value": None}
    director = Director(0.5, {}, quiet=lambda: reason["value"], desk=True)
    director.submit(event("landmark", cue=True))
    reason["value"] = "podcast playing"
    director.submit(event("research_result", research_id="r1", cue=True))
    director.submit(event("alert", "critical", alert_id="a1"))
    assert director._take().kind == "alert"
    assert director._take() is None  # the queued landmark was purged, the new one dropped
    reason["value"] = None
    director.submit(event("landmark", cue=True))
    assert director._take().kind == "landmark"


def test_quiet_skips_banter(crew):
    director = Director(0.5, {}, crew=crew, banter=5, desk=True, quiet=lambda: "podcast playing")
    director._idle_since = -1e9
    director._banter_retry = -1e9
    assert director._banter_skip(0.0) == "podcast playing"


def test_broken_quiet_hook_is_not_quiet():
    def broken():
        raise RuntimeError("boom")

    director = Director(0.5, {}, quiet=broken, desk=True)
    director.submit(event("landmark", cue=True))
    assert director._take().kind == "landmark"


async def test_audio_focus_releases_every_other_source():
    focus = AudioFocus()
    released = []

    async def music():
        released.append("music")

    async def broken():
        raise RuntimeError("stuck")

    async def hung():
        await asyncio.sleep(60)

    focus = AudioFocus(release_timeout_s=0.05)
    focus.register("music", music)
    focus.register("radio", broken)
    focus.register("tape", hung)
    focus.register("podcasts", lambda: None)  # never called for its own claim
    assert await focus.claim("podcasts") == ["radio", "tape"]
    assert released == ["music"] and focus.owner is None  # the claimant must not play
    focus.register("radio", music)
    focus.register("tape", music)
    assert await focus.claim("podcasts") == [] and focus.owner == "podcasts"


def test_runtime_quiet_reason_takes_the_first_quiet_service():
    runtime = SimpleNamespace(
        services=[
            SimpleNamespace(),  # no hook at all
            SimpleNamespace(quiet_reason=lambda: None),
            SimpleNamespace(quiet_reason=lambda: "podcast playing"),
        ]
    )
    assert _Runtime._quiet_reason(runtime) == "podcast playing"


async def test_scene_event_writes_a_crew_scene_on_its_topic(tmp_path, crew):
    chat_ = chat(tmp_path, crew)
    chat_.scene_context = lambda: SceneContext(
        "music playing", (SceneTopic("song", "s", "SECRET SONG"),)
    )
    finished = event(
        "podcast_finished",
        summary="The crew just finished an episode.",
        facts=["Memory prices may peak."],
        scene=True,
    )
    assert await consume(chat_.interject(finished)) == ["Hello.", "Hi.", "Indeed."]
    prompt = chat_.llm.requests[0][1]
    assert "Topic for this scene: The crew just finished an episode." in prompt
    assert "Memory prices may peak." in prompt
    assert "SECRET SONG" not in prompt


async def test_scene_event_topic_without_scene_context(tmp_path, crew):
    chat_ = chat(tmp_path, crew)
    finished = event("podcast_finished", summary="Finished TWiT.", scene=True)
    assert await consume(chat_.interject(finished))
    assert "Topic for this scene: Finished TWiT." in chat_.llm.requests[0][1]


async def test_scene_event_with_one_member_is_an_ordinary_interjection(tmp_path, crew):
    solo = Crew([crew.carrier], crew.carrier.id)
    chat_ = conversation(tmp_path, solo, [[LLMChunk(text="What a show.")]])
    finished = event("podcast_finished", summary="Finished TWiT.", scene=True)
    assert await consume(chat_.interject(finished)) == ["What a show."]
    messages = chat_.llm.requests[0][0]
    assert "Finished TWiT." in messages[-1].text


def test_requested_answers_speak_while_quiet():
    director = Director(0.5, {}, quiet=lambda: "podcast playing", desk=True)
    director.submit(event("research_result", research_id="r", requested=True, cue=True))
    assert director._take().kind == "research_result"


def test_quiet_time_does_not_count_as_idle(crew):
    reason = {"value": "podcast playing"}
    clock = {"now": 0.0}
    director = Director(
        0.5,
        {},
        clock=lambda: clock["now"],
        crew=crew,
        banter=5,
        desk=True,
        quiet=lambda: reason["value"],
    )
    clock["now"] = 3600.0
    director._take()
    reason["value"] = None  # the Commander paused the episode
    assert director._banter_skip(clock["now"]) is not None


async def test_blocked_scene_event_falls_back_to_one_companion(tmp_path, crew):
    chat_ = conversation(tmp_path, crew, [[LLMChunk(text="What a show.")]])
    chat_.banter_blocked = lambda: "pending action confirmation"
    finished = event("podcast_finished", summary="Finished TWiT.", scene=True, speaker_id="mira")
    assert await consume(chat_.interject(finished)) == ["What a show."]


async def test_scene_event_does_not_spend_the_banter_budget(tmp_path, crew):
    chat_ = chat(tmp_path, crew)
    spent = []
    chat_.banter_started = lambda: spent.append(1)
    finished = event("podcast_finished", summary="Finished TWiT.", scene=True)
    assert await consume(chat_.interject(finished))
    assert spent == []


async def test_a_slow_service_hook_does_not_delay_another_service():
    from familiar.voice import VoiceSession

    seen = []
    gate = asyncio.Event()

    class Slow:
        name = "pear"

        async def speech_state(self, state):
            await gate.wait()

    class Fast:
        name = "podcasts"

        async def speech_state(self, state):
            seen.append(state)

    session = SimpleNamespace(
        services=[Slow(), Fast()],
        _speech_busy=set(),
        _speech_tasks={},
        _event_kind=None,
        director=None,
        _user_busy=False,
        _notify_service=VoiceSession._notify_service,
    )
    VoiceSession._busy(session, "user", True)
    VoiceSession._busy(session, "user", False)
    VoiceSession._busy(session, "speaking", True)
    for _ in range(5):
        await asyncio.sleep(0)
    assert [state.speaking for state in seen] == [False, False, True]
    gate.set()
    await asyncio.gather(*session._speech_tasks.values())
