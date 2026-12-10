"""Podcasts (ADR 0032): feeds, played state, matching, playback rules and crew events."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from familiar.interfaces import SpeechState
from familiar_music.podcasts.feeds import Feed, duration, parse, plain_text
from familiar_music.podcasts.matching import best_match
from familiar_music.podcasts.player import Playback
from familiar_music.podcasts.service import PodcastService
from familiar_music.podcasts.store import PodcastStore


@pytest.fixture(autouse=True)
def isolated_data(monkeypatch, tmp_path):
    monkeypatch.setenv("FAMILIAR_DATA_DIR", str(tmp_path / "data"))


def rss(title, episodes):
    items = "".join(
        f"""<item><title>{name}</title><guid>{guid}</guid>
        <pubDate>{date}</pubDate><itunes:duration>{length}</itunes:duration>
        <description><![CDATA[{notes}]]></description>
        <enclosure url="https://cdn.example/{guid}.mp3?sig=SECRET" type="audio/mpeg"/></item>"""
        for guid, name, date, length, notes in episodes
    )
    return (
        '<?xml version="1.0"?><rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">'
        f"<channel><title>{title}</title>{items}</channel></rss>"
    ).encode()


def day(n):
    return (datetime(2026, 12, 1, tzinfo=UTC) + timedelta(days=n)).strftime(
        "%a, %d %b %Y %H:%M:%S GMT"
    )


TWIT = rss(
    "This Week in Tech (Audio)",
    [
        ("t3", "TWiT 3", day(3), "1:00:00", "<p>Episode three news about chips and AI.</p>" * 4),
        ("t1", "TWiT 1", day(1), "3600", "<p>One</p>"),
        ("t2", "TWiT 2", day(2), "60:00", "<p>Two &amp; more</p>"),
    ],
)
MACS = rss("MacBreak Weekly", [("m1", "MBW 1", day(1), "100", "")])


def test_parse_orders_newest_first_and_cleans_titles():
    feed = parse(TWIT)
    assert feed.title == "This Week in Tech"
    assert [episode.guid for episode in feed.episodes] == ["t3", "t2", "t1"]
    assert feed.episodes[1].notes == "Two & more"
    assert feed.episodes[0].duration_s == 3600


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("1697", 1697), ("28:17", 1697), ("3:21:10", 12070), ("", None), ("soon", None)],
)
def test_duration_forms(value, seconds):
    assert duration(value) == seconds


def test_plain_text_keeps_paragraphs():
    assert plain_text("<p>One&nbsp;line</p><ul><li>a</li><li>b</li></ul>") == "One line\na\nb"


@pytest.fixture
def store(tmp_path):
    result = PodcastStore(tmp_path / "state" / "podcasts.sqlite")
    yield result
    result.close()


def test_store_file_is_private(tmp_path, store):
    assert (tmp_path / "state" / "podcasts.sqlite").stat().st_mode & 0o077 == 0


def test_import_marks_all_but_the_newest_played(store):
    feed_id = store.add_feed("https://feeds.example/twit?auth=SECRET", parse(TWIT))
    assert store.oldest_unplayed(feed_id).title == "TWiT 3"
    assert store.shows()[0].unplayed == 1


def test_refresh_adds_new_episodes_unplayed_and_keeps_state(store):
    feed_id = store.add_feed("u", parse(TWIT))
    newer = parse(TWIT)
    extra = parse(rss("x", [("t4", "TWiT 4", day(4), "60", "Four")])).episodes
    assert store.merge(feed_id, Feed(newer.title, extra + newer.episodes)) == 1
    assert store.oldest_unplayed(feed_id).title == "TWiT 3"  # catch-up order
    assert store.shows()[0].unplayed == 2


def test_unfinished_wins_over_order(store):
    feed_id = store.add_feed("u", parse(TWIT))
    episode = store.oldest_unplayed(feed_id)
    store.save_position(episode.id, 600)
    assert store.unfinished().id == episode.id
    store.mark_played(episode.id)
    assert store.unfinished() is None and store.oldest_unplayed(feed_id) is None


def test_matching_by_acronym_alias_and_fuzzy(store):
    store.add_feed("a", parse(TWIT))
    machines = store.add_feed("b", parse(rss("Intelligent Machines (Audio)", [])))
    store.set_aliases(machines, ["twig"])
    shows = store.shows()
    assert best_match("TWiT", shows).title == "This Week in Tech"
    assert best_match("this week in tech", shows).title == "This Week in Tech"
    assert best_match("intelligent machine", shows).title == "Intelligent Machines"
    assert best_match("twig", shows).title == "Intelligent Machines"
    assert best_match("cooking with gas", shows) is None


class FakePlayer:
    def __init__(self):
        self.url = None
        self.idle, self.paused = True, False
        self.position, self.duration = None, None
        self.ended = None
        self.calls = []
        self.fail_load = self.fail_stop = False

    async def load(self, url, start, *, paused):
        self.calls.append(("load", start, paused))
        self.url, self.position, self.paused, self.idle = url, start, paused, False
        self.duration, self.ended = 3600.0, None
        if self.fail_load:
            raise RuntimeError("mpv gone")

    async def playback(self):
        return Playback(self.idle, self.paused, self.position, self.duration, self.ended)

    async def pause(self):
        self.calls.append(("pause",))
        self.paused = True

    async def resume(self):
        self.calls.append(("resume",))
        self.paused = False

    async def seek_back(self, seconds):
        self.calls.append(("seek_back", seconds))
        self.position = max(0.0, self.position - seconds)

    async def stop(self):
        if self.fail_stop:
            raise RuntimeError("mpv did not answer")
        self.idle, self.position = True, None

    async def aclose(self):
        self.calls.append(("aclose",))


class FakeFocus:
    def __init__(self):
        self.releases, self.claims, self.failing = {}, [], []

    def register(self, name, release):
        self.releases[name] = release

    async def claim(self, name):
        self.claims.append(name)
        return list(self.failing)


class FakeSummarizer:
    enabled = True

    def __init__(self, text="A short summary of chips and AI."):
        self.text, self.seen = text, []

    async def summarize(self, notes):
        self.seen.append(notes)
        return self.text


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def service(store, **overrides):
    feeds = {"twit": TWIT, "macs": MACS}

    async def fetcher(url, settings):
        return parse(feeds[url])

    clock = Clock()
    settings = {
        "audio_focus": FakeFocus(),
        "summarize_over_chars": 100,
        "resume_grace_s": 0,
        **overrides,
    }
    result = PodcastService(
        settings,
        store=store,
        player=FakePlayer(),
        fetcher=fetcher,
        summarizer=FakeSummarizer(),
        clock=clock,
    )
    return result, clock


async def test_play_claims_focus_and_goes_quiet(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    result = await podcasts._execute("play_podcast", show="twit")
    assert result["status"] == "playing" and result["episode"] == "TWiT 3"
    assert result["published"] == "December 4, 2026"
    assert podcasts._focus.claims == ["podcasts"]
    assert podcasts.quiet_reason() == "podcast playing"
    await podcasts._execute("pause_podcast")
    assert podcasts.quiet_reason() is None  # a paused episode lets banter back


async def test_everything_played_needs_insisting(store):
    feed_id = store.add_feed("twit", parse(TWIT))
    store.mark_played(store.oldest_unplayed(feed_id).id)
    podcasts, _ = service(store)
    refused = await podcasts._execute("play_podcast", show="This Week in Tech")
    assert refused["status"] == "already played" and podcasts.current is None
    assert podcasts._focus.claims == []  # the music keeps playing
    insisted = await podcasts._execute("play_podcast", show="twit", insist=True)
    assert insisted["episode"] == "TWiT 3" and podcasts.player.calls[0] == ("load", 0.0, False)


async def test_unknown_show_lists_the_shows(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    result = await podcasts._execute("play_podcast", show="cooking")
    assert result["shows"] == ["This Week in Tech"]


async def test_place_is_kept_and_resumed_in_a_later_session(tmp_path):
    path = tmp_path / "podcasts.sqlite"
    store = PodcastStore(path)
    store.add_feed("twit", parse(TWIT))
    first, clock = service(store)
    await first._execute("play_podcast", show="twit")
    first.player.position = 1234.0
    await first.aclose()  # closes its store, like a session ending
    later, _ = service(PodcastStore(path))
    later._capture_offer()
    offer = later._resume_offer()
    assert "stopped 20 minutes 34 seconds in" in offer.data["summary"]
    assert offer.data["speaker"] == "dj" and offer.data["cue"]
    result = await later._execute("resume_podcast")
    assert result["continuing_from"] == "20 minutes 34 seconds"
    assert later.player.calls[0] == ("load", 1234.0, False)


async def test_resume_offer_waits_and_comes_once(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, clock = service(store, resume_offer_delay_s=45)
    podcasts._started_at = 0.0
    assert not podcasts._offer_due()
    clock.now = 50
    assert podcasts._offer_due()
    assert podcasts._resume_offer() is None  # nothing unfinished
    assert not podcasts._offer_due()


async def test_skip_marks_played_and_starts_nothing(store):
    feed_id = store.add_feed("twit", parse(TWIT))
    extra = parse(rss("x", [("t4", "TWiT 4", day(4), "60", "Four")])).episodes
    store.merge(feed_id, Feed("This Week in Tech", extra + parse(TWIT).episodes))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    result = await podcasts._execute("skip_podcast")
    assert result["skipped"] == "TWiT 3" and result["next_unplayed"] == "TWiT 4"
    assert podcasts.current is None and podcasts.player.idle


async def test_speech_pauses_and_resumes_five_seconds_back(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.position = 100.0
    await podcasts.speech_state(SpeechState(listening=True))
    await podcasts.speech_state(SpeechState(listening=True, speaking=True))
    assert podcasts.player.paused and podcasts.quiet_reason() == "podcast playing"
    await podcasts.speech_state(SpeechState())
    await podcasts._resume_task
    assert not podcasts.player.paused and podcasts.player.position == 95.0
    assert podcasts.player.calls.count(("pause",)) == 1


async def test_critical_alert_pauses_the_episode(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    await podcasts.speech_state(SpeechState(speaking=True, critical=True))
    assert podcasts.player.paused


async def test_started_during_a_reply_waits_for_silence(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts.speech_state(SpeechState(speaking=True))
    await podcasts._execute("play_podcast", show="twit")
    assert podcasts.player.calls[0] == ("load", 0.0, True)
    await podcasts.speech_state(SpeechState())
    await podcasts._resume_task
    assert not podcasts.player.paused


async def test_user_pause_is_not_undone_by_speech(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    await podcasts.speech_state(SpeechState(speaking=True))
    await podcasts._execute("pause_podcast")
    await podcasts.speech_state(SpeechState())
    assert podcasts.player.paused


async def test_music_taking_focus_pauses_and_keeps_the_place(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.position = 300.0
    await podcasts._focus.releases["podcasts"]()
    assert podcasts.player.paused and not podcasts.playing
    assert store.unfinished().position_s == 300.0


async def test_finished_episode_is_played_and_starts_a_scene_from_the_summary(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, clock = service(store)
    await podcasts._execute("play_podcast", show="twit")
    await asyncio.gather(*podcasts._tasks)  # long notes: summarised in the background
    podcasts.player.position = 3590.0
    assert await podcasts.poll() is None
    podcasts.player.idle, podcasts.player.position = True, None
    podcasts.player.ended = "eof"
    event = await podcasts.poll()
    assert event.kind == "podcast_finished" and event.priority == "notable"
    assert event.data["scene"] and event.data["cue"]
    assert event.data["facts"] == ["A short summary of chips and AI."]
    assert podcasts.current is None and podcasts.quiet_reason() is None
    assert store.shows()[0].unplayed == 0


async def test_empty_notes_make_the_crew_grumble(store):
    store.add_feed("macs", parse(MACS))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="macbreak")
    podcasts.player.position = 3599.0
    await podcasts.poll()
    podcasts.player.idle, podcasts.player.ended = True, "eof"
    event = await podcasts.poll()
    assert "boring" in event.data["summary"] and "facts" not in event.data


async def test_stream_that_stops_early_keeps_its_place(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.position = 700.0
    await podcasts.poll()
    podcasts.player.idle = True
    assert await podcasts.poll() is None
    assert store.unfinished().position_s == 700.0


async def test_opening_stream_is_not_mistaken_for_the_end(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, clock = service(store)
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.idle, podcasts.player.position = True, None  # mpv still opening the URL
    assert await podcasts.poll() is None and podcasts.current is not None


async def test_refresh_merges_feeds(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts.refresh()
    assert store.shows()[0].unplayed == 1


async def test_tools_belong_to_the_dj():
    podcasts, _ = service(PodcastStore.__new__(PodcastStore))
    roles = {tool.spec.name: tool.role for tool in podcasts.service_tools()}
    assert roles["play_podcast"] == "dj" and roles["list_podcasts"] is None


async def test_push_to_talk_handover_rewinds_once(store):
    """Listening, a brief all-clear while the reply starts, then speaking: one pause, one rewind."""
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store, resume_grace_s=0.05)
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.position = 100.0
    await podcasts.speech_state(SpeechState(listening=True))
    await podcasts.speech_state(SpeechState())
    await podcasts.speech_state(SpeechState(speaking=True))
    await podcasts.speech_state(SpeechState())
    await podcasts._resume_task
    assert podcasts.player.position == 95.0
    assert podcasts.player.calls.count(("seek_back", 5)) == 1


async def test_music_that_will_not_pause_keeps_the_podcast_off(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    podcasts._focus.failing = ["music"]
    result = await podcasts._execute("play_podcast", show="twit")
    assert "did not pause" in result["error"] and podcasts.current is None
    assert podcasts.player.calls == []


async def test_skip_that_cannot_stop_changes_nothing(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.fail_stop = True
    assert "error" in await podcasts._execute("skip_podcast")
    assert podcasts.current is not None and podcasts.quiet_reason() == "podcast playing"
    assert store.shows()[0].unplayed == 1


async def test_short_episode_that_failed_to_open_is_not_played(store):
    store.add_feed("macs", parse(MACS))
    podcasts, clock = service(store)
    await podcasts._execute("play_podcast", show="macbreak")
    podcasts.player.idle, podcasts.player.position = True, None
    podcasts.player.ended = "error"
    assert await podcasts.poll() is None
    assert store.shows()[0].unplayed == 1


async def test_stream_cut_by_the_network_is_not_finished(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.position = 1800.0
    await podcasts.poll()
    podcasts.player.idle, podcasts.player.ended = True, "eof"  # premature eof mid-episode
    assert await podcasts.poll() is None
    assert store.unfinished().position_s == 1800.0


async def test_eof_without_a_duration_still_finishes(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.duration = None
    podcasts._duration = None
    podcasts.player.position = 50.0
    await podcasts.poll()
    podcasts._duration = None
    podcasts.player.idle, podcasts.player.ended, podcasts.player.position = True, "eof", None
    assert (await podcasts.poll()).kind == "podcast_finished"


async def test_an_interrupted_replay_keeps_its_place(store):
    feed_id = store.add_feed("twit", parse(TWIT))
    store.mark_played(store.oldest_unplayed(feed_id).id)
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit", insist=True)
    podcasts.player.position = 900.0
    await podcasts._execute("pause_podcast")
    again, _ = service(store)
    result = await again._execute("play_podcast", show="twit")
    assert result["continuing_from"] == "15 minutes"


async def test_the_finish_waits_for_a_summary_in_progress(store):
    store.add_feed("twit", parse(TWIT))
    gate = asyncio.Event()

    class SlowSummarizer(FakeSummarizer):
        async def summarize(self, notes):
            await gate.wait()
            return "Late but useful summary."

    podcasts, _ = service(store)
    podcasts.summarizer = SlowSummarizer()
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.position = 3590.0
    await podcasts.poll()
    podcasts.player.idle, podcasts.player.ended = True, "eof"
    finishing = asyncio.create_task(podcasts.poll())
    await asyncio.sleep(0)
    gate.set()
    assert (await finishing).data["facts"] == ["Late but useful summary."]


async def test_resume_offer_is_not_spent_while_an_episode_is_loaded(store):
    feed_id = store.add_feed("twit", parse(TWIT))
    store.save_position(store.oldest_unplayed(feed_id).id, 600)
    podcasts, clock = service(store, resume_offer_delay_s=0)
    podcasts._started_at = 0.0
    podcasts._capture_offer()
    podcasts.current = store.oldest_unplayed(feed_id)
    assert not podcasts._offer_due()
    podcasts.current = None
    assert podcasts._offer_due() and podcasts._resume_offer() is not None


def test_a_removed_show_is_not_resurrected_by_a_late_refresh(store):
    feed_id = store.add_feed("twit", parse(TWIT))
    store.remove_feed(feed_id)
    assert store.merge(feed_id, parse(TWIT)) == 0
    new_id = store.add_feed("macs", parse(MACS))
    assert new_id != feed_id  # ids are never reused


def test_items_without_guid_survive_rotating_signed_urls():
    first = rss("x", [("", "Ep", day(1), "60", "n")]).replace(b"<guid></guid>", b"")
    second = first.replace(b"sig=SECRET", b"sig=ROTATED")
    assert parse(first).episodes[0].guid == parse(second).episodes[0].guid


def test_httpx_request_logs_hide_feed_tokens(caplog):
    import logging

    import familiar_music.podcasts.feeds  # noqa: F401  (installs the filter)

    with caplog.at_level(logging.INFO, logger="httpx"):
        logging.getLogger("httpx").info(
            'HTTP Request: %s %s "%s"', "GET", "https://x.example/rss?auth=TOKEN", "200 OK"
        )
    assert "TOKEN" not in caplog.text and "https://x.example/rss?…" in caplog.text


def test_store_uses_wal_and_a_private_directory(tmp_path, monkeypatch):
    from familiar_music.podcasts.store import default_path

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    path = default_path({})
    store = PodcastStore(path)
    assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert path.parent.stat().st_mode & 0o077 == 0
    store.close()


def test_a_custom_database_never_chmods_an_existing_directory(tmp_path):
    tmp_path.chmod(0o755)
    PodcastStore(tmp_path / "mine.sqlite").close()
    assert tmp_path.stat().st_mode & 0o777 == 0o755


async def test_lost_stop_reply_still_skips_when_mpv_is_idle(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")

    async def stop_then_lose_reply():
        podcasts.player.idle = True
        raise RuntimeError("reply lost")

    podcasts.player.stop = stop_then_lose_reply
    assert (await podcasts._execute("skip_podcast"))["skipped"] == "TWiT 3"
    assert store.shows()[0].unplayed == 0


async def test_failed_load_keeps_the_resume_offer(store):
    feed_id = store.add_feed("twit", parse(TWIT))
    store.save_position(store.oldest_unplayed(feed_id).id, 600)
    store.add_feed("macs", parse(MACS))
    podcasts, _ = service(store, resume_offer_delay_s=0)
    podcasts._started_at = 0.0
    podcasts._capture_offer()
    podcasts.player.fail_load = True
    assert "error" in await podcasts._execute("play_podcast", show="macbreak")
    podcasts.current = None
    assert podcasts._offer_due()


async def test_episode_that_ends_between_polls_is_finished(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.idle, podcasts.player.position, podcasts.player.ended = True, None, "eof"
    assert (await podcasts.poll()).kind == "podcast_finished"


async def test_stopping_during_the_summary_wait_is_not_swallowed(store):
    store.add_feed("twit", parse(TWIT))
    never = asyncio.Event()

    class StuckSummarizer(FakeSummarizer):
        async def summarize(self, notes):
            await never.wait()

    podcasts, _ = service(store)
    podcasts.summarizer = StuckSummarizer()
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.position = 3590.0
    await podcasts.poll()
    podcasts.player.idle, podcasts.player.ended = True, "eof"
    finishing = asyncio.create_task(podcasts.poll())
    await asyncio.sleep(0.01)
    finishing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await finishing
    await podcasts.aclose()


async def test_player_keeps_an_end_event_that_beats_the_load_reply():
    from familiar_music.podcasts.player import PodcastPlayer

    player = PodcastPlayer({"socket_name": "unused.sock"})

    async def request(*command):
        if command[0] == "loadfile":  # reader handles the reply and a fast end-file first
            player._deliver({"event": "end-file", "playlist_entry_id": 6, "reason": "stop"})
            player._deliver({"event": "end-file", "playlist_entry_id": 7, "reason": "eof"})
            return {"playlist_entry_id": 7}
        return None

    player._request = request
    await player.load("https://cdn.example/a.mp3", 0, paused=False)
    assert player.ended == "eof"
    player._deliver({"event": "end-file", "playlist_entry_id": 6, "reason": "stop"})
    assert player.ended == "eof"  # the replaced file's event never counts


async def test_a_start_during_a_reply_asks_the_dj_to_be_brief(store):
    """Live 2026-12-10: a 14 s theatrical reply kept the new episode silent all along."""
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts.speech_state(SpeechState(speaking=True))
    result = await podcasts._execute("play_podcast", show="twit")
    assert "one short sentence" in result["note"]
    quiet, _ = service(store)
    assert "note" not in await quiet._execute("play_podcast", show="twit")


async def test_anyone_can_tell_how_long_the_episode_lasts_and_what_is_left(store):
    """Live 2026-12-10: "How long does it last?" got "I don't know" from a strict persona."""
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    assert await podcasts._execute("podcast_status") == {"status": "No podcast episode is loaded"}
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.position = 750.0
    status = await podcasts._execute("podcast_status")
    assert status["length"] == "1 hour" and status["position"] == "12 minutes 30 seconds"
    assert status["time_left"] == "47 minutes 30 seconds" and status["status"] == "playing"
    assert "of 1 hour, 47 minutes 30 seconds left" in podcasts.describe()
    roles = {tool.spec.name: tool.role for tool in podcasts.service_tools()}
    assert roles["podcast_status"] is None


async def test_unknown_length_still_describes_the_place(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    podcasts._duration, podcasts.player.duration, podcasts.player.position = None, None, 90.0
    await podcasts._execute("podcast_status")
    assert podcasts.describe().endswith("(1 minute 30 seconds in).")


async def test_status_after_an_unseen_end_does_not_claim_playing(store):
    store.add_feed("twit", parse(TWIT))
    podcasts, _ = service(store)
    await podcasts._execute("play_podcast", show="twit")
    podcasts.player.position = 3000.0
    await podcasts.poll()
    podcasts.player.idle, podcasts.player.ended, podcasts.player.position = True, "error", None
    status = await podcasts._execute("podcast_status")
    assert status["status"] == "The episode has just stopped"
    assert podcasts.current is not None  # the poll still records the stop
    assert await podcasts.poll() is None and store.unfinished().position_s == 3000.0
