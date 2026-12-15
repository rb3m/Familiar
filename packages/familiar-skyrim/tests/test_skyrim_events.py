"""Tests for the Skyrim Special Edition event detector and adapter."""

from pathlib import Path

import pytest
from familiar_skyrim.adapter import SkyrimAdapter
from familiar_skyrim.events import EventDetector
from familiar_skyrim.telemetry import SkyrimState, parse_snapshot

# Skill order: OneHanded TwoHanded Marksman Block Smithing HeavyArmor LightArmor
# Pickpocket Lockpicking Sneak Alchemy Speechcraft Alteration Conjuration
# Destruction Illusion Restoration Enchanting
SAMPLE_SNAPSHOT = """\
FORMAT|1
SESSION|abc123
STATE|connected
PLAYER|200|200|180|180|180|180|27|11264|0|0|1|17.82|7
MENUS|HUD Menu
CELL|The Winking Skeever
WORLD|Skyrim
LOCATION|The Winking Skeever
POS|100|200|50
SKILLS|25|30|18|62|50|35|20|48|55|24|60|22|15|70|33|44|55|66
END
"""


def _base_state(**overrides) -> SkyrimState:
    state = parse_snapshot(SAMPLE_SNAPSHOT)
    assert state is not None
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


def _skills(**changes) -> dict:
    skills = dict(_base_state().skills)
    skills.update(changes)
    return skills


def test_seed_and_session_change_produce_no_events():
    detector = EventDetector(clock=lambda: 10.0)
    assert detector.update(_base_state()) == []
    # Same session still quiet on an unchanged snapshot.
    assert detector.update(_base_state()) == []

    # Disconnect resets; reconnecting to a higher-level save must reseed quietly.
    detector.update(SkyrimState(connected=False))
    assert detector.update(_base_state(level=40, session_id="zzz", dragon_souls=12)) == []

    # A quickload between polls (new session_id) also reseeds without events.
    assert detector.update(_base_state(level=41, session_id="yyy")) == []


def test_player_low_health_hysteresis():
    detector = EventDetector(clock=lambda: 10.0)
    detector.update(_base_state())

    # Just above the threshold: no event. At the threshold: critical event.
    assert detector.update(_base_state(hp=62, max_hp=200)) == []
    events = detector.update(_base_state(hp=60, max_hp=200))
    assert [ev.kind for ev in events] == ["player_low_health"]
    assert events[0].priority == "critical"
    assert "30%" in events[0].data["summary"]

    # Partial recovery below the recover threshold does not re-fire or clear.
    assert detector.update(_base_state(hp=100, max_hp=200)) == []
    # Full recovery clears the latch; a later drop fires again.
    assert detector.update(_base_state(hp=110, max_hp=200)) == []
    events = detector.update(_base_state(hp=60, max_hp=200))
    assert [ev.kind for ev in events] == ["player_low_health"]


def test_quiet_menu_defers_non_critical_and_flushes_after():
    detector = EventDetector(clock=lambda: 10.0)
    assert detector.is_quiet_menu(("HUD Menu",)) is False
    assert detector.is_quiet_menu(("InventoryMenu",)) is True
    assert detector.is_quiet_menu(("HUD Menu", "MapMenu")) is True
    assert detector.is_dialogue(("HUD Menu", "Dialogue Menu")) is True
    assert detector.is_silent_menu(("InventoryMenu", "TweenMenu", "HUD Menu")) is False
    assert detector.is_silent_menu(("Dialogue Menu", "HUD Menu")) is True
    assert detector.is_silent_menu(("InventoryMenu", "Book Menu")) is True
    assert detector.is_silent_menu(("HUD Menu",)) is False

    detector.update(_base_state())
    # A dragon soul absorbed while the inventory is open is deferred.
    quiet = ("InventoryMenu", "HUD Menu")
    assert detector.update(_base_state(menus=quiet, dragon_souls=8)) == []
    assert detector.update(_base_state(menus=quiet, dragon_souls=8)) == []
    flushed = detector.update(_base_state(dragon_souls=8))
    assert [ev.kind for ev in flushed] == ["dragon_soul"]


def test_critical_events_pass_through_quiet_menus():
    detector = EventDetector(clock=lambda: 10.0)
    detector.update(_base_state())
    events = detector.update(_base_state(menus=("InventoryMenu", "HUD Menu"), hp=40, max_hp=200))
    assert [ev.kind for ev in events] == ["player_low_health"]


def test_hard_battle_thresholds_and_paused_time():
    now = [10.0]
    detector = EventDetector(clock=lambda: now[0])
    detector.update(_base_state(hp=200, max_hp=200))

    # Trivial fight: no HP loss, short duration -> no event.
    now[0] = 15.0
    detector.update(_base_state(in_combat=True, hp=200, max_hp=200))
    now[0] = 18.0
    assert detector.update(_base_state(in_combat=False, hp=200, max_hp=200)) == []

    # Hard fight: health dips far below the loss threshold.
    now[0] = 20.0
    detector.update(_base_state(in_combat=True, hp=200, max_hp=200))
    now[0] = 24.0
    events = detector.update(_base_state(in_combat=False, hp=60, max_hp=200))
    battle = next(ev for ev in events if ev.kind == "hard_battle")
    assert battle.priority == "notable"
    assert battle.data["min_hp_pct"] == 30
    assert "The Winking Skeever" in battle.data["summary"]

    # Long fight with no damage also counts as hard; menu time is excluded.
    now[0] = 30.0
    detector.update(_base_state(in_combat=True, hp=200, max_hp=200))
    now[0] = 40.0
    detector.update(_base_state(in_combat=True, hp=200, max_hp=200, menus=("InventoryMenu",)))
    now[0] = 50.0
    detector.update(_base_state(in_combat=True, hp=200, max_hp=200, menus=("InventoryMenu",)))
    now[0] = 52.0
    assert detector.update(_base_state(in_combat=False, hp=200, max_hp=200)) == []
    now[0] = 60.0
    detector.update(_base_state(in_combat=True, hp=200, max_hp=200))
    now[0] = 81.0
    events = detector.update(_base_state(in_combat=False, hp=200, max_hp=200))
    battle = next(ev for ev in events if ev.kind == "hard_battle")
    assert "21 seconds" in " ".join(battle.data["facts"])


def test_level_up_lists_skills_that_rose():
    detector = EventDetector(clock=lambda: 10.0)
    detector.update(_base_state())

    events = detector.update(_base_state(level=28, skills=_skills(Sneak=26, Destruction=72)))
    level_up = next(ev for ev in events if ev.kind == "level_up")
    assert level_up.priority == "notable"
    assert "level 28" in level_up.data["summary"]
    facts = " ".join(level_up.data["facts"])
    assert "Sneak 24→26" in facts
    assert "Destruction 33→72" in facts
    assert "Archery" not in facts

    # Another level with no skill gains: no risen line, still advice.
    events = detector.update(_base_state(level=29))
    level_up = next(ev for ev in events if ev.kind == "level_up")
    facts = " ".join(level_up.data["facts"])
    assert "Skills that rose" not in facts
    assert "advice" in facts


def test_skill_milestone_crossings():
    detector = EventDetector(clock=lambda: 10.0)
    detector.update(_base_state())  # Sneak 24 at seed.

    # Just below the milestone: nothing. At 25: one crossing.
    assert detector.update(_base_state(skills=_skills(Sneak=24.9))) == []
    events = detector.update(_base_state(skills=_skills(Sneak=25)))
    assert [ev.kind for ev in events] == ["skill_milestone"]
    assert events[0].data["summary"] == "Sneak reached 25."
    assert events[0].priority == "ambient"

    # No re-fire inside the same band; a big jump fires one event per crossing.
    assert detector.update(_base_state(skills=_skills(Sneak=49))) == []
    events = detector.update(_base_state(skills=_skills(Sneak=51)))
    assert [ev.data["milestone"] for ev in events] == [50]


def test_dragon_soul_absorbed():
    detector = EventDetector(clock=lambda: 10.0)
    detector.update(_base_state())
    assert detector.update(_base_state(dragon_souls=7)) == []
    events = detector.update(_base_state(dragon_souls=8))
    assert [ev.kind for ev in events] == ["dragon_soul"]
    assert events[0].priority == "notable"
    assert events[0].data["summary"] == "The Dragonborn absorbed a dragon soul; now has 8."


def test_location_arrival_debounce_repeat_and_cell_fallback():
    now = [10.0]
    detector = EventDetector(clock=lambda: now[0])
    detector.update(_base_state())

    # A new place must settle before it counts.
    now[0] = 11.0
    assert detector.update(_base_state(location="Dragonsreach")) == []
    now[0] = 12.0
    assert detector.update(_base_state(location="Dragonsreach")) == []
    now[0] = 13.1
    events = detector.update(_base_state(location="Dragonsreach"))
    assert [ev.kind for ev in events] == ["location_arrival"]
    assert events[0].data["summary"] == "Arrived at Dragonsreach."

    # Rapid flips never settle and produce nothing.
    now[0] = 14.0
    detector.update(_base_state(location="Bleak Falls Barrow"))
    now[0] = 14.5
    assert detector.update(_base_state(location="Sky Haven Temple")) == []

    # Re-entering a recently seen place within arrival_repeat_s stays quiet.
    now[0] = 15.0
    detector.update(_base_state(location="The Winking Skeever"))
    now[0] = 18.0
    assert detector.update(_base_state(location="The Winking Skeever")) == []

    # Empty LOCATION outdoors falls back to a named CELL.
    now[0] = 700.0
    detector.update(_base_state(location="", cell=""))
    now[0] = 701.0
    detector.update(_base_state(location="", cell="Whiterun"))
    now[0] = 704.0
    events = detector.update(_base_state(location="", cell="Whiterun"))
    assert [ev.kind for ev in events] == ["location_arrival"]
    assert events[0].data["place"] == "Whiterun"


def test_big_gold_gain_threshold_and_cooldown():
    now = [100.0]
    detector = EventDetector(clock=lambda: now[0])
    detector.update(_base_state())

    now[0] = 101.0
    assert detector.update(_base_state(gold=11264 + 499)) == []
    now[0] = 102.0
    events = detector.update(_base_state(gold=11264 + 499 + 500))
    assert [ev.kind for ev in events] == ["big_gold_gain"]
    assert events[0].data["summary"] == "The Dragonborn gained 500 gold (now 12263)."

    # Cooldown suppresses further big gains.
    now[0] = 105.0
    assert detector.update(_base_state(gold=12263 + 500)) == []
    now[0] = 133.0
    events = detector.update(_base_state(gold=12763 + 500))
    assert [ev.kind for ev in events] == ["big_gold_gain"]


@pytest.mark.asyncio
async def test_adapter_snapshot_describe_actions_and_watch(tmp_path: Path):
    telemetry = tmp_path / "telemetry.txt"
    telemetry.write_text(SAMPLE_SNAPSHOT, encoding="utf-8")
    adapter = SkyrimAdapter({"telemetry_file": str(telemetry)})
    adapter._poll()

    snap = await adapter.snapshot()
    assert snap["connected"] is True
    assert snap["paused"] is False
    assert snap["driving"] is True
    assert snap["cell"] == "The Winking Skeever"
    assert snap["worldspace"] == "Skyrim"
    assert snap["level"] == 27
    assert snap["gold"] == 11264
    assert snap["hp_pct"] == 100
    assert snap["dragon_souls"] == 7
    assert snap["in_interior"] is True

    desc = adapter.describe()
    assert "Skyrim Special Edition — The Winking Skeever" in desc
    assert "evening (17.8h)" in desc
    assert "Level 27" in desc
    assert "HP 200/200 (100%)" in desc
    assert "Dragon souls 7" in desc
    assert "combat" not in desc
    scene = adapter.scene_context()
    assert scene.frame == desc
    assert scene.topics == ()

    where = adapter.whereabouts()
    assert where is not None
    assert where["place"] == "The Winking Skeever"
    assert where["activity"] == "exploring"

    sample = adapter.watch_sample()
    assert sample.valid is True
    assert set(sample.values) == {"health", "magicka", "stamina"}
    assert sample.values["health"] == 100.0
    assert set(adapter.watchables()) == {"health", "magicka", "stamina"}

    build = await adapter.perform("character_build", {})
    assert build["status"] == "done"
    assert build["level"] == 27
    assert len(build["skills"]) == 18
    assert build["skills"]["One-Handed"] == 25
    assert build["skills"]["Archery"] == 18
    assert build["skill_details"]["Destruction"]["attribute"] == "Magicka"
    assert build["skill_details"]["Sneak"]["attribute"] == "Stamina"

    unknown = await adapter.perform("shout", {})
    assert unknown["status"] == "unknown"

    # A banter menu holds events but leaves the crew free to talk.
    telemetry.write_text(
        SAMPLE_SNAPSHOT.replace("MENUS|HUD Menu", "MENUS|InventoryMenu;HUD Menu"),
        encoding="utf-8",
    )
    adapter._poll()
    assert (await adapter.snapshot())["paused"] is False

    # A silent menu pauses the adapter and invalidates watch samples.
    telemetry.write_text(
        SAMPLE_SNAPSHOT.replace("MENUS|HUD Menu", "MENUS|Dialogue Menu;HUD Menu"),
        encoding="utf-8",
    )
    adapter._poll()
    snap = await adapter.snapshot()
    assert snap["connected"] is True
    assert snap["paused"] is True
    assert snap["driving"] is False
    assert adapter.watch_sample().valid is False

    # Disconnected: snapshot flags it and actions are unavailable.
    telemetry.write_text("FORMAT|1\nSESSION|zzz\nSTATE|disconnected\nEND\n", encoding="utf-8")
    adapter._poll()
    snap = await adapter.snapshot()
    assert snap["connected"] is False
    assert snap["paused"] is True
    assert adapter.describe() == ""
    assert adapter.whereabouts() is None
    unavailable = await adapter.perform("character_build", {})
    assert unavailable["status"] == "unavailable"
    await adapter.aclose()
