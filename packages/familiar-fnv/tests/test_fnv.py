"""Tests for the Fallout: New Vegas telemetry bridge, events, and adapter."""

from argparse import Namespace
from pathlib import Path

import pytest
from familiar_fnv.adapter import FnvAdapter
from familiar_fnv.commands import FnvProbe
from familiar_fnv.events import EventDetector
from familiar_fnv.geo import MarkerMap, compass_bearing
from familiar_fnv.script import MAX_SCRIPT_BYTES, install_scripts, render_scripts, render_udfs
from familiar_fnv.telemetry import (
    FactionStanding,
    FnvState,
    ItemPickup,
    MapMarker,
    PartyMember,
    TelemetryReader,
    _parse_pickups,
    parse_snapshot,
)

SAMPLE_SNAPSHOT = """\
STATE|connected
SESSION|424242
PLAYER|180|220|7|45|110|200|120|840|0|0|0|0|14.50|4|22|1
CELL|Novac
WORLD|Mojave Wasteland
QUEST|Come Fly With Me
WEAPON|That Gun
RADIO|Radio New Vegas
SPECIAL|5|7|6|4|8|7|6
SKILLS|25|30|18|62|50|35|20|48|55|42|60|22|15
PARTY|Boone|190|220|0|0
PARTY|ED-E|150|150|0|0
FACTION|NCR|0.60|0.00
FACTION|Caesar's Legion|0.00|0.90
END
"""


def _base_state(**overrides) -> FnvState:
    state = parse_snapshot(SAMPLE_SNAPSHOT)
    assert state is not None
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


def test_parse_snapshot_fields_and_faction_matrix():
    state = parse_snapshot(SAMPLE_SNAPSHOT)
    assert state is not None
    assert state.connected is True
    assert state.session_id == "424242"
    assert state.hp == 180
    assert state.max_hp == 220
    assert state.level == 7
    assert state.cell == "Novac"
    assert state.worldspace == "Mojave Wasteland"
    assert state.active_quest == "Come Fly With Me"
    assert state.weapon == "That Gun"
    assert state.radio == "Radio New Vegas"
    assert state.special["Intelligence"] == 8
    assert state.skills["Guns"] == 62
    assert len(state.party) == 2
    assert state.party[0].name == "Boone"
    assert state.factions[0].label == "Liked"
    assert state.factions[0].stance == "love"
    assert state.factions[1].label == "Vilified"
    assert state.factions[1].stance == "hate"

    mixed = parse_snapshot(
        "STATE|connected\n"
        "PLAYER|100|100|1|0|0|100|0|0|0|0|0|0|12|0|0|0\n"
        "FACTION|A|0.60|0.60\nFACTION|B|0.90|0.60\nFACTION|C|0.60|0.90\nEND\n"
    )
    assert mixed is not None
    assert [f.label for f in mixed.factions] == ["Unpredictable", "Dark Hero", "Soft-Hearted Devil"]


def test_partial_snapshot_rejected_and_previous_state_retained(tmp_path: Path):
    telemetry = tmp_path / "familiar_telemetry.txt"
    telemetry.write_text(SAMPLE_SNAPSHOT, encoding="utf-8")
    reader = TelemetryReader(telemetry, None)
    assert reader.poll_snapshot().cell == "Novac"
    assert reader.last_valid is True

    # Mid-write truncation (missing PLAYER and END) must not overwrite valid state.
    telemetry.write_text("STATE|connected\n", encoding="utf-8")
    kept = reader.poll_snapshot()
    assert reader.last_valid is False
    assert kept.cell == "Novac"
    assert kept.level == 7

    # Malformed PLAYER row with too few fields must also be rejected.
    telemetry.write_text("STATE|connected\nPLAYER|180\nEND\n", encoding="utf-8")
    kept2 = reader.poll_snapshot()
    assert reader.last_valid is False
    assert kept2.cell == "Novac"
    assert kept2.level == 7


def test_non_finite_values_do_not_crash():
    pickups = _parse_pickups("PICKUP|Weird Gun|nan|inf\n")
    assert len(pickups) == 1
    assert pickups[0].value == 0
    assert pickups[0].item_type == "item"


def test_party_low_health_and_hysteresis():
    detector = EventDetector(clock=lambda: 100.0)
    ede = PartyMember("ED-E", hp=150, max_hp=150, in_combat=False, dead=False)
    detector.update(_base_state(), [])

    low_boone = PartyMember("Boone", hp=60, max_hp=220, in_combat=True, dead=False)
    events = detector.update(_base_state(party=(low_boone, ede)), [])
    assert [ev.kind for ev in events] == ["party_low_health"]
    assert events[0].priority == "critical"
    assert "Boone" in events[0].data["summary"]

    assert detector.update(_base_state(party=(low_boone, ede)), []) == []

    healed_boone = PartyMember("Boone", hp=180, max_hp=220, in_combat=False, dead=False)
    assert detector.update(_base_state(party=(healed_boone, ede)), []) == []
    events_again = detector.update(_base_state(party=(low_boone, ede)), [])
    assert [ev.kind for ev in events_again] == ["party_low_health"]


def test_hard_battle_ignores_paused_time_and_checks_exit_hp():
    now = [10.0]
    detector = EventDetector(clock=lambda: now[0])
    detector.update(_base_state(in_combat=False, hp=220, max_hp=220, kills=10), [])

    # Start trivial combat, pause in menu for 60s, exit combat with full HP and 0 kills.
    now[0] = 15.0
    detector.update(_base_state(in_combat=True, hp=220, max_hp=220, kills=10), [])
    now[0] = 75.0
    detector.update(_base_state(in_combat=True, hp=220, max_hp=220, kills=10, menu_mode=1013), [])
    now[0] = 76.0
    assert detector.update(_base_state(in_combat=False, hp=220, max_hp=220, kills=10), []) == []

    # Real hard battle: exit sample drops HP sharply.
    now[0] = 100.0
    detector.update(_base_state(in_combat=True, hp=220, max_hp=220, kills=10), [])
    now[0] = 104.0
    events = detector.update(_base_state(in_combat=False, hp=75, max_hp=220, kills=12), [])
    battle = next(ev for ev in events if ev.kind == "hard_battle_survived")
    assert battle.data["kills"] == 2
    assert battle.data["min_hp_pct"] == 34


def test_disconnect_and_session_change_reset_detector():
    detector = EventDetector(clock=lambda: 10.0)
    detector.update(_base_state(level=7, session_id="111"), [])
    detector.update(FnvState(connected=False), [])
    # Reconnect on a higher-level save must reseed, not fire a fake level_up.
    assert detector.update(_base_state(level=15, session_id="222"), []) == []

    # Quickload between polls (new session_id) must also reseed cleanly.
    assert detector.update(_base_state(level=20, session_id="333"), []) == []


def test_level_up_includes_skills_and_advice():
    detector = EventDetector(clock=lambda: 10.0)
    detector.update(_base_state(level=7), [])

    events = detector.update(_base_state(level=8), [])
    assert [ev.kind for ev in events] == ["level_up"]
    facts = " ".join(events[0].data["facts"])
    assert "Guns 62" in facts
    assert "That Gun" in facts


def test_quest_completed_is_unnamed_from_global_counter():
    detector = EventDetector(clock=lambda: 10.0)
    detector.update(_base_state(active_quest="Come Fly With Me", quests_completed=4), [])

    events = detector.update(_base_state(active_quest="Other Quest", quests_completed=5), [])
    assert [ev.kind for ev in events] == ["quest_completed"]
    assert events[0].data["summary"] == "The Courier completed a mission."
    assert events[0].data["quests_completed"] == 5


def test_reputation_and_party_join():
    detector = EventDetector(clock=lambda: 10.0)
    detector.update(_base_state(), [])

    new_factions = (
        FactionStanding("NCR", 90.0, 0.0, 3, 0, "Idolized", "love"),
        FactionStanding("Caesar's Legion", 0.0, 90.0, 0, 3, "Vilified", "hate"),
    )
    new_party = (
        *_base_state().party,
        PartyMember("Veronica", hp=200, max_hp=200, in_combat=False, dead=False),
    )
    events = detector.update(_base_state(factions=new_factions, party=new_party), [])
    kinds = {ev.kind for ev in events}
    assert {"reputation_changed", "party_joined"} <= kinds
    rep = next(ev for ev in events if ev.kind == "reputation_changed")
    assert rep.data["stance"] == "love"
    assert "Idolized" in rep.data["summary"]


def test_big_item_pickup_preserved_across_seed_and_cooldown():
    now = [100.0]
    detector = EventDetector(clock=lambda: now[0])
    # First batch during seeding is preserved and processed on the next tick.
    first_pickups = [
        ItemPickup("Bottle Cap", 1000, "misc"),
        ItemPickup("Anti-Materiel Rifle", 5600, "weapon"),
    ]
    assert detector.update(_base_state(), first_pickups) == []

    events = detector.update(_base_state(), [])
    assert [ev.kind for ev in events] == ["big_item_found"]
    assert "Anti-Materiel Rifle" in events[0].data["summary"]

    now[0] = 105.0
    assert detector.update(_base_state(), [ItemPickup("Power Armor", 3200, "armor")]) == []


def test_quiet_menus_defer_until_gameplay_resumes():
    detector = EventDetector(clock=lambda: 10.0)
    assert detector.is_quiet_menu(1004) is False  # HUDMainMenu is normal gameplay
    assert detector.is_quiet_menu(1003) is True  # Pip-Boy Stats
    assert detector.is_quiet_menu(1023) is True  # Pip-Boy Data
    assert detector.is_silent_menu(1002) is False  # Pip-Boy Inventory: crew may talk
    assert detector.is_silent_menu(1009) is True  # Dialogue
    assert detector.is_silent_menu(1004) is False

    detector.update(_base_state(menu_mode=0), [])
    # Quest finishes in dialogue (1009), then transitions to Pip-Boy (1002): stays deferred!
    assert detector.update(_base_state(menu_mode=1009, quests_completed=5), []) == []
    assert detector.update(_base_state(menu_mode=1002, quests_completed=5), []) == []

    # Back to gameplay (0): flushes!
    after = detector.update(_base_state(menu_mode=0, quests_completed=5), [])
    assert [ev.kind for ev in after] == ["quest_completed"]


def test_radio_tuned_mr_new_vegas():
    detector = EventDetector(clock=lambda: 10.0)
    detector.update(_base_state(radio=""), [])

    events = detector.update(_base_state(radio="Radio New Vegas"), [])
    assert [ev.kind for ev in events] == ["radio_tuned"]
    assert events[0].data["host"] == "Mr. New Vegas"


@pytest.mark.asyncio
async def test_adapter_describe_scene_context_watchable_and_tools(tmp_path: Path):
    telemetry = tmp_path / "familiar_telemetry.txt"
    events_file = tmp_path / "familiar_events.txt"
    telemetry.write_text(SAMPLE_SNAPSHOT, encoding="utf-8")

    adapter = FnvAdapter({"telemetry_file": str(telemetry), "events_file": str(events_file)})
    adapter._poll()

    snap = await adapter.snapshot()
    assert snap["connected"] is True
    assert snap["paused"] is False
    assert snap["cell"] == "Novac"

    desc = adapter.describe()
    assert "Novac" in desc
    assert "Boone" in desc
    assert "Faction alignment rule" in desc
    assert "NCR (Liked)" in desc
    assert "Caesar's Legion (Vilified)" in desc
    assert "Mr. New Vegas" in desc

    scene = adapter.scene_context()
    families = {t.family for t in scene.topics}
    assert {"fnv_party", "fnv_faction", "fnv_radio"} <= families

    where = adapter.whereabouts()
    assert where is not None
    assert where["place"] == "Novac"

    sample = adapter.watch_sample()
    assert sample.valid is True
    assert sample.values["radiation"] == 45.0

    build = await adapter.perform("character_build", {})
    assert build["status"] == "done"
    assert build["skills"]["Guns"] == 62
    assert build["skills"]["Energy Weapons"] == 30

    party = await adapter.perform("party_status", {})
    assert len(party["party"]) == 2

    factions = await adapter.perform("faction_standings", {})
    assert len(factions["factions"]) == 2


def test_script_renderer_and_installer_backups(tmp_path: Path):
    scripts = render_scripts()
    udfs = render_udfs()
    assert set(scripts) == {
        "ln_familiar.txt",
        "gr_familiar.txt",
        "xm_familiar.txt",
        "gx_familiar.txt",
    }
    assert set(udfs) == {"familiar_tick.txt", "familiar_onadd.txt", "familiar_markers.txt"}
    assert 'CompileScript "familiar_tick.txt"' in scripts["ln_familiar.txt"]
    assert 'CompileScript "familiar_onadd.txt"' in scripts["gr_familiar.txt"]
    assert 'CompileScript "familiar_markers.txt"' in scripts["ln_familiar.txt"]
    assert "(begin function" not in scripts["ln_familiar.txt"]
    assert "(begin function" not in scripts["gr_familiar.txt"]

    tick = udfs["familiar_tick.txt"]
    onadd = udfs["familiar_onadd.txt"]
    assert "%t" not in tick
    assert "Player.GetCaps" not in tick
    assert "Player.GetWorldspace" not in tick
    assert "Player.GetParentWorldspace" in tick
    assert 'WriteStringToFile "familiar_telemetry.txt" 0 "%z" sOut' in tick
    assert "rItem.GetValueAlt" in onadd
    assert 'WriteStringToFile "familiar_events.txt" 1 "%z" sLine' in onadd
    assert "POS|%.1f|%.1f|%.1f" in tick
    assert 'GetPCMiscStat "Locations Discovered"' in tick
    assert "rWorld != rMarkerWorld" in tick
    assert "iLocsDiscovered > iMarkerLocs" in tick
    assert "GetRefsInCell" not in tick
    markers = udfs["familiar_markers.txt"]
    assert "GetWorldspacePersistentCell rWorld" in markers
    assert "GetRefsInCell rPersist 32" in markers
    assert "BuildRef 0 16" in markers
    assert "MARKER|%z|%g|%.1f|%.1f|%g" in markers
    assert 'WriteStringToFile "familiar_markers.txt" 0 "%z" sOut' in markers
    for script in (*scripts.values(), *udfs.values()):
        assert len(script.replace("\n", "\r\n").encode()) < MAX_SCRIPT_BYTES
        assert "%t" not in script
        assert "$" not in script

    scripts_dir = tmp_path / "Data/NVSE/plugins/scripts"
    udf_dir = tmp_path / "Data/NVSE/user_defined_functions"
    written, backups = install_scripts(scripts_dir, udf_dir)
    assert len(written) == 7
    assert backups == []

    # Re-installing backs up existing files; a third install preserves that original backup.
    _, backups2 = install_scripts(scripts_dir, udf_dir)
    assert len(backups2) == 7
    _, backups3 = install_scripts(scripts_dir, udf_dir)
    assert backups3 == []


def test_telemetry_reader_tails_only_complete_lines(tmp_path: Path):
    telemetry = tmp_path / "familiar_telemetry.txt"
    events_file = tmp_path / "familiar_events.txt"
    events_file.write_text("PICKUP|Old Gun|600|40\n", encoding="utf-8")

    reader = TelemetryReader(telemetry, events_file)
    assert reader.poll_pickups() == []

    # Partial line without newline must not be consumed yet.
    with events_file.open("a", encoding="utf-8") as handle:
        handle.write("PICKUP|Gauss Rifle|4800|4")
    assert reader.poll_pickups() == []

    # Completing the line delivers the full pickup.
    with events_file.open("a", encoding="utf-8") as handle:
        handle.write("0\n")
    pickups = reader.poll_pickups()
    assert len(pickups) == 1
    assert pickups[0].name == "Gauss Rifle"
    assert pickups[0].item_type == "weapon"


def _geo_snapshot(extra: str = "POS|700|-700|420\n", *, count: int = 3) -> str:
    return SAMPLE_SNAPSHOT.replace(
        "CELL|Novac", f"CELL|Secret Cave\nWORLD_ID|000da726\nLOCS|{count}\n{extra.rstrip()}"
    )


def _marker_snapshot(*, session: str = "424242", count: int = 3) -> str:
    return (
        "WORLD|Mojave Wasteland\n"
        f"WORLD_ID|000da726\nSESSION|{session}\nLOCS|{count}\n"
        "MARKER|Novac|2|0|0|2\n"
        "MARKER|Secret Cave|0|700|700|5\n"
        "MARKER|Marked Camp|1|7700|-700|3\n"
        "MARKER|Distant City|2|70700|-700|1\n"
        "MARKER|Invalid|2|nan|0|2\nEND\n"
    )


def test_position_parsing():
    state = parse_snapshot(_geo_snapshot("POS|-700.5|+20.1|420.2\n"))
    assert state is not None
    assert state.position == (-700.5, 20.1, 420.2)
    assert state.locations_discovered == 3

    for line in ("POS|inf|0|0", "POS|oops|0|0", "POS|0|0"):
        state = parse_snapshot(_geo_snapshot(line))
        assert state is not None
        assert state.position is None


@pytest.mark.parametrize(
    ("dx", "dy", "expected"),
    [
        (0, 1, "N"),
        (1, 1, "NE"),
        (1, 0, "E"),
        (1, -1, "SE"),
        (0, -1, "S"),
        (-1, -1, "SW"),
        (-1, 0, "W"),
        (-1, 1, "NW"),
    ],
)
def test_compass_bearing(dx, dy, expected):
    assert compass_bearing(dx, dy) == expected


def test_marker_planar_distance():
    marker = MapMarker("Novac", 2, 210, 280, 2)
    assert MarkerMap().measure((0, 0, 1000), marker).distance_m == 5.0


def test_marker_reader_rejects_partial_or_mismatched_data(tmp_path: Path):
    telemetry = tmp_path / "telemetry.txt"
    markers = tmp_path / "familiar_markers.txt"
    telemetry.write_text(_geo_snapshot())
    reader = TelemetryReader(telemetry, None, markers_file=markers)
    for text in (
        _marker_snapshot().removesuffix("END\n"),
        _marker_snapshot(session="old"),
        _marker_snapshot(count=4),
        _marker_snapshot().replace("000da726", "00000002"),
    ):
        markers.write_text(text)
        assert not reader.poll_snapshot().markers_loaded

    markers.write_text(_marker_snapshot())
    state = reader.poll_snapshot()
    assert state.markers_loaded
    assert len(state.markers) == 4
    assert state.markers[1].name == ""
    telemetry.write_text(_geo_snapshot().replace("SESSION|424242", "SESSION|111111"))
    assert reader.poll_snapshot().markers == ()


@pytest.mark.asyncio
async def test_spoiler_free_outdoor_location_tool_and_probe(tmp_path, capsys):
    telemetry = tmp_path / "telemetry.txt"
    telemetry.write_text(_geo_snapshot())
    (tmp_path / "familiar_markers.txt").write_text(_marker_snapshot())
    adapter = FnvAdapter({"telemetry_file": str(telemetry)})
    adapter._poll()
    assert "~14 m southeast of Novac (Mojave Wasteland)" in adapter.describe()
    assert "an undiscovered location about 20 m north" in adapter.describe()
    assert adapter.whereabouts()["place_key"] == "mojave wasteland:novac"
    assert adapter.actions()["nearby_places"].read_only is True
    places = await adapter.perform("nearby_places", {})
    assert places["status"] == "done"
    assert places["places"] == [
        {"name": "Novac", "category": "settlement", "distance_m": 14, "direction": "NW"},
        {"name": "Marked Camp", "category": "encampment", "distance_m": 100, "direction": "E"},
    ]
    assert places["undiscovered"] == [{"distance_m": 20, "direction": "N"}]
    assert "Secret Cave" not in repr((adapter.describe(), places, await adapter.snapshot()))
    assert FnvProbe().run(Namespace(telemetry_file=str(telemetry)), {}) == 0
    output = capsys.readouterr().out
    assert "Location: ~14 m southeast of Novac" in output
    assert "Map markers: 4" in output
    assert "Secret Cave" not in output

    telemetry.write_text(
        _geo_snapshot()
        .replace("CELL|Secret Cave", "CELL|Dino Bite Gift Shop")
        .replace("|0|0|0|0|14.50", "|0|0|0|1|14.50")
    )
    adapter._poll()
    assert "Dino Bite Gift Shop" in adapter.describe()
    assert "southeast of Novac" not in adapter.describe()
    assert adapter.whereabouts()["place"] == "Dino Bite Gift Shop"
    assert (await adapter.perform("nearby_places", {}))["status"] == "unavailable"


def test_whereabouts_uses_only_discovered_places_in_range():
    state = _base_state(
        position=(0, 0, 0),
        markers=(MapMarker("Marked Camp", 1, 0, 0, 3), MapMarker("Novac", 2, 28001, 0, 2)),
    )
    marker_map = MarkerMap()
    assert "Marked Camp" in marker_map.describe(state)
    assert marker_map.place(state) == "Mojave Wasteland"
    state.markers = (*state.markers, MapMarker("Novac", 2, 28000, 0, 2))
    assert marker_map.place(state) == "Novac"


def test_landmark_arrival_requires_crossing_and_has_per_landmark_cooldown():
    now = [10.0]
    detector = EventDetector(clock=lambda: now[0])
    landmarks = (
        MapMarker("Novac", 2, 0, 0, 2),
        MapMarker("Marked Camp", 1, 14000, 0, 3),
        MapMarker("Secret Cave", 0, 0, 0, 5),
    )
    far = _base_state(position=(7000, 0, 0), markers=landmarks)
    near = _base_state(position=(0, 0, 0), cell="Secret Cave", markers=landmarks)
    camp = _base_state(position=(14000, 0, 0), markers=landmarks)
    assert detector.update(far, []) == []
    events = detector.update(near, [])
    assert [event.kind for event in events] == ["landmark_nearby"]
    assert events[0].data["place"] == "Novac"
    assert events[0].data["memory_arrival"] is True
    assert detector.update(near, []) == []
    assert detector.update(camp, [])[0].data["place"] == "Marked Camp"
    assert detector.update(near, []) == []
    now[0] += 180
    assert detector.update(near, []) == []
    assert detector.update(far, []) == []
    assert detector.update(near, [])[0].data["place"] == "Novac"


@pytest.mark.parametrize(
    ("distance_m", "previous_visibility", "place"),
    [
        (100, 0, "New Landmark"),
        (100, 1, "New Landmark"),
        (10, 2, "New Landmark"),
        (100, 2, None),
    ],
)
def test_discovery_event_uses_flip_or_close_marker(distance_m, previous_visibility, place):
    detector = EventDetector()
    x = distance_m * 70
    old = _base_state(
        position=(0, 0, 0),
        locations_discovered=3,
        markers=(MapMarker("", previous_visibility, x, 0, 2),),
    )
    current = _base_state(
        position=(0, 0, 0),
        locations_discovered=4,
        markers=(MapMarker("New Landmark", 2, x, 0, 2),),
    )
    assert detector.update(old, []) == []
    events = detector.update(current, [])
    assert [event.kind for event in events] == ["location_discovered"]
    assert events[0].priority == "notable"
    assert events[0].data["memory_salience"] == 0.65
    assert events[0].data.get("place") == place
    assert detector.update(current, []) == []
