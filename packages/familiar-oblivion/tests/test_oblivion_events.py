"""Tests for the Oblivion Remastered event detector."""

import random

import pytest
from familiar_oblivion.events import EventDetector, format_place_name
from familiar_oblivion.telemetry import OblivionState, parse_snapshot

SNAPSHOT = """\
FORMAT|1
SESSION|abc123
STATE|connected
PLAYER|100|100|50|50|100|100|10|1000|0|0|0|12.0|0|0|0|0|0|0|0|0
MENUS|0|
CELL|LOC_FN_ImperialDungeon01
WORLD|Tamriel
REGION|Heartlands
POS|1|2|3
ATTRIBUTES|31|32|33|34|35|36|37|38
SKILLS|20|20|20|20|20|20|20|20|20|20|20|20|20|20|20|20|20|20|20|20|20
STATS|5|1|2|0
END
"""


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FixedRng(random.Random):
    def __init__(self, value: float) -> None:
        super().__init__()
        self.value = value

    def random(self) -> float:
        return self.value


def _state(**overrides) -> OblivionState:
    state = parse_snapshot(SNAPSHOT)
    assert state is not None
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


def _seeded(rng_value: float = 0.99, **overrides):
    clock = Clock()
    detector = EventDetector(clock=clock, rng=FixedRng(rng_value))
    assert detector.update(_state(**overrides)) == []
    return detector, clock


def _kinds(events) -> list[str]:
    return [ev.kind for ev in events]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("LOC_FN_ImperialDungeon01", "Imperial Dungeon 01"),
        ("LOC_FN_Chorrol", "Chorrol"),
        ("Market District", "Market District"),
        ("", ""),
    ],
)
def test_format_place_name(raw, expected):
    assert format_place_name(raw) == expected


def test_format_place_name_override_wins():
    assert format_place_name("LOC_FN_X1", {"LOC_FN_X1": "Kvatch"}) == "Kvatch"


def test_seed_and_session_change_are_silent():
    detector, _ = _seeded()
    assert detector.update(_state()) == []
    detector.update(OblivionState(connected=False))
    assert detector.update(_state(level=40, session_id="zzz", gold=99999)) == []


def test_quiet_rules():
    detector, _ = _seeded()
    assert not detector.is_quiet(_state(menu_mode=0))
    assert not detector.is_silent(_state(menu_mode=0))
    assert detector.is_quiet(_state(menu_mode=1))
    assert not detector.is_silent(_state(menu_mode=1))
    assert detector.is_quiet(_state(menu_mode=2))
    assert detector.is_silent(_state(menu_mode=2))
    assert detector.is_quiet(_state(menus=("InventoryMenu",)))


def test_exterior_wilderness_falls_back_to_region_and_worldspace():
    detector, _ = _seeded()
    assert detector.place_name(_state(cell="", region="Heartlands", worldspace="Tamriel")) == (
        "Heartlands"
    )
    assert detector.place_name(_state(cell="", region="", worldspace="Tamriel")) == "Tamriel"
    assert detector.is_silent(_state(menu_mode=2))
    assert not detector.is_silent(_state(menus=("HUDMenu",)))


def test_low_hp_hysteresis_and_critical_while_quiet():
    detector, _ = _seeded()
    events = detector.update(_state(hp=20, menu_mode=2))
    assert _kinds(events) == ["player_low_hp"]
    assert events[0].priority == "critical"
    assert detector.update(_state(hp=40)) == []
    assert detector.update(_state(hp=60)) == []
    assert _kinds(detector.update(_state(hp=10))) == ["player_low_hp"]


def test_hard_battle_survived():
    detector, clock = _seeded()
    detector.update(_state(in_combat=True))
    clock.now = 5.0
    detector.update(_state(in_combat=True, hp=30))
    clock.now = 6.0
    events = detector.update(_state(in_combat=False, hp=40))
    assert _kinds(events) == ["hard_battle_survived"]
    assert "Imperial Dungeon 01" in events[0].data["summary"]


def test_easy_battle_is_silent():
    detector, clock = _seeded()
    detector.update(_state(in_combat=True))
    clock.now = 2.0
    assert detector.update(_state(in_combat=False, hp=95)) == []


def test_ready_to_level_and_level_up():
    detector, _ = _seeded()
    events = detector.update(_state(ready_to_level=True))
    assert _kinds(events) == ["ready_to_level"]
    assert "bed" in events[0].data["facts"][0]
    assert detector.update(_state(ready_to_level=True)) == []
    events = detector.update(_state(level=11))
    assert _kinds(events) == ["level_up"]
    assert events[0].data["level"] == 11


def test_skill_milestone_ranks():
    detector, _ = _seeded()
    skills = dict(_state().skills)
    skills["blade"] = 25
    skills["alchemy"] = 51
    events = detector.update(_state(skills=skills))
    # Alchemy 51 crosses both 25 and 50.
    assert _kinds(events) == ["skill_milestone"] * 3
    ranks = [(ev.data["skill"], ev.data["rank"]) for ev in events]
    assert ("Blade", "Apprentice") in ranks
    assert ("Alchemy", "Apprentice") in ranks and ("Alchemy", "Journeyman") in ranks
    assert detector.update(_state(skills=skills)) == []


def test_counters_isles_and_bounty():
    detector, _ = _seeded()
    events = detector.update(_state(oblivion_gates_shut=2, quests_completed=3, in_se_world=True))
    assert _kinds(events) == ["oblivion_gate_shut", "quest_completed", "shivering_isles_entered"]
    events = detector.update(_state(oblivion_gates_shut=2, quests_completed=3, in_se_world=False))
    assert _kinds(events) == ["shivering_isles_left"]
    assert detector.update(_state(bounty=10)) == []
    assert _kinds(detector.update(_state(bounty=100))) == ["bounty_gained"]
    assert detector.update(_state(bounty=0)) == []


def test_location_arrival_settles_and_repeats():
    detector, clock = _seeded()
    assert detector.update(_state(cell="LOC_FN_Chorrol")) == []
    clock.now = 3.0
    events = detector.update(_state(cell="LOC_FN_Chorrol"))
    assert _kinds(events) == ["location_arrived"]
    assert events[0].data["place"] == "Chorrol"
    clock.now = 4.0
    assert detector.update(_state(cell="LOC_FN_Chorrol")) == []


def test_big_gold_with_cooldown():
    detector, clock = _seeded()
    assert _kinds(detector.update(_state(gold=2000))) == ["big_gold"]
    clock.now = 5.0
    assert detector.update(_state(gold=4000)) == []
    clock.now = 60.0
    assert _kinds(detector.update(_state(gold=6000))) == ["big_gold"]


def test_menus_defer_then_flush():
    detector, _ = _seeded()
    assert detector.update(_state(level=11, menu_mode=2)) == []
    flushed = detector.update(_state(level=11, gold=2000))
    assert _kinds(flushed) == ["level_up", "big_gold"]


def _arrive(detector, clock, place: str, at: float):
    clock.now = at
    first = detector.update(_state(cell=place))
    clock.now = at + 3.0
    return [*first, *detector.update(_state(cell=place))]


def test_radio_daydream_routed_to_dj_on_arrival():
    detector, clock = _seeded(rng_value=0.0)
    events = _arrive(detector, clock, "LOC_FN_Skingrad", 1000.0)
    assert sorted(_kinds(events)) == ["location_arrived", "radio_daydream"]
    daydream = next(ev for ev in events if ev.kind == "radio_daydream")
    assert daydream.priority == "ambient"
    assert daydream.data["speaker"] == "dj"
    assert daydream.data["place"] == "Skingrad"
    assert daydream.data["region"] == "Heartlands"
    assert "oldies radio station" in daydream.data["summary"]
    assert "Three Dog" in daydream.data["summary"]


def test_radio_daydream_respects_uptime_cooldown_and_chance():
    detector, clock = _seeded(rng_value=0.0)
    assert "radio_daydream" not in _kinds(_arrive(detector, clock, "LOC_FN_Early", 100.0))
    assert "radio_daydream" in _kinds(_arrive(detector, clock, "LOC_FN_Skingrad", 1000.0))
    assert "radio_daydream" not in _kinds(_arrive(detector, clock, "LOC_FN_Bruma", 1100.0))
    assert "radio_daydream" in _kinds(_arrive(detector, clock, "LOC_FN_Anvil", 4000.0))

    unlucky, clock = _seeded(rng_value=0.99)
    assert "radio_daydream" not in _kinds(_arrive(unlucky, clock, "LOC_FN_Skingrad", 1000.0))


def test_radio_daydream_skipped_in_combat_and_menus():
    detector, clock = _seeded(rng_value=0.0)
    clock.now = 1000.0
    detector.update(_state(cell="LOC_FN_A", in_combat=True))
    clock.now = 1003.0
    assert "radio_daydream" not in _kinds(detector.update(_state(cell="LOC_FN_A", in_combat=True)))

    detector, clock = _seeded(rng_value=0.0)
    clock.now = 1000.0
    detector.update(_state(cell="LOC_FN_A", menu_mode=2))
    clock.now = 1003.0
    assert detector.update(_state(cell="LOC_FN_A", menu_mode=2)) == []


def test_radio_daydream_calm_play_once_per_window():
    detector, clock = _seeded(rng_value=0.0)
    clock.now = 1000.0
    assert _kinds(detector.update(_state())) == ["radio_daydream"]
    clock.now = 1001.0
    assert detector.update(_state()) == []
