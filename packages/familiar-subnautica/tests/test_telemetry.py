"""Telemetry parsing and reader tests for Subnautica."""

import os
from pathlib import Path

import pytest
from familiar_subnautica.paths import _discover_game_dir, find_paths
from familiar_subnautica.telemetry import TelemetryReader, parse_snapshot

HEAD = """\
FORMAT|1
SESSION|ab12cd34|2026-12-15T10:00:00.000Z|Survival
PLAYER|80|100|45|90|60|55|123.4|Kelp Forest|1|Dive|0|0|18.5|3|0.25
POS|10.5|-123.4|-50
EQUIP|Fins|None|Rebreather|None|Tank
"""

TAIL = "QUIET|0|1|0|1\nEND\n"

SNAPSHOT = (
    HEAD
    + "VEHICLE|seamoth|Moth|150|200|700|1000|100|200|0\n"
    + "CYCLOPS|Standard|1|35|2|3|0|1|1|1\n"
    + "BASE|1|1|0|500|1000|0.8|1\n"
    + "EVENT|1|2026-12-15T10:00:01.000Z|damage|player|Crabsnake|Normal|20|2\n"
    + "EVENT|2|2026-12-15T10:00:02.000Z|eat|CookedPeeper|Cooked Peeper|31|0|0\n"
    + TAIL
)


def test_parse_full_snapshot():
    state = parse_snapshot(SNAPSHOT)
    assert state is not None and state.connected
    assert (state.session_id, state.game_mode, state.format_version) == ("ab12cd34", "Survival", 1)
    assert state.hp_pct == pytest.approx(80.0)
    assert state.o2_pct == pytest.approx(50.0)
    assert (state.depth_m, state.biome, state.underwater, state.motor_mode) == (
        123.4,
        "Kelp Forest",
        True,
        "Dive",
    )
    assert state.day == 3 and state.day_fraction == 0.25 and state.temp_c == 18.5
    assert state.position == (10.5, -123.4, -50.0)
    assert state.equipment.foots == "Fins" and state.equipment.tank == "Tank"
    assert state.vehicle is not None and state.vehicle.kind == "seamoth"
    assert state.vehicle.power_pct == pytest.approx(70.0)
    assert state.cyclops is not None and state.cyclops.leaks == 3 and state.cyclops.engine_on
    assert state.base.inside and state.base.leaking and state.base.power == 500
    assert state.quiet.pda_open and state.quiet.voice_playing and not state.quiet.quiet
    assert [e.kind for e in state.events] == ["damage", "eat"]
    assert state.events[0].fields == ("player", "Crabsnake", "Normal", "20", "2")


@pytest.mark.parametrize(("suffix", "crush_depth_m"), [("", 0.0), ("|900.5", 900.5)])
def test_parse_cyclops_crush_depth(suffix: str, crush_depth_m: float):
    state = parse_snapshot(HEAD + f"CYCLOPS|Standard|1|35|2|3|0|1|1|1{suffix}\n" + TAIL)
    assert state is not None and state.cyclops is not None
    assert state.cyclops.engine_on
    assert state.cyclops.crush_depth_m == crush_depth_m


def test_parse_legacy_survival_mode():
    state = parse_snapshot(HEAD.replace("|Survival\n", "|None\n") + TAIL)
    assert state is not None
    assert state.game_mode == "Survival"


def test_optional_records_absent_or_none():
    state = parse_snapshot(HEAD + "VEHICLE|none\n" + TAIL)
    assert state is not None
    assert state.vehicle is None and state.cyclops is None and state.events == ()
    assert state.quiet.pda_open is True


@pytest.mark.parametrize(
    "text",
    [
        "",
        SNAPSHOT.replace("END\n", ""),  # mid-write: no END
        SNAPSHOT.replace("FORMAT|1", "FORMAT|2"),
        SNAPSHOT.replace("PLAYER|", "PLAYX|"),
        SNAPSHOT.replace("SESSION|", "SESSIO|"),
    ],
)
def test_incomplete_or_wrong_format_is_rejected(text: str):
    assert parse_snapshot(text) is None


def test_malformed_numbers_and_short_records_are_tolerated():
    text = HEAD.replace("|123.4|", "|nan|").replace("POS|10.5|-123.4|-50", "POS|1|2") + TAIL
    state = parse_snapshot(text)
    assert state is not None
    assert state.depth_m == 0.0
    assert state.position is None


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def _events(*seqs: int) -> str:
    return "".join(f"EVENT|{s}|2026-12-15T10:00:00.000Z|eat|x\n" for s in seqs)


def test_reader_tracks_new_events_and_ring_gap(tmp_path: Path):
    telemetry = tmp_path / "telemetry.txt"
    reader = TelemetryReader(telemetry)
    assert reader.poll_snapshot().connected is False

    _write(telemetry, HEAD + _events(1, 2) + TAIL)
    reader.poll_snapshot()
    assert reader.last_valid and reader.fresh()
    assert [e.seq for e in reader.new_events] == [1, 2] and not reader.ring_gap

    reader.poll_snapshot()  # unchanged file: nothing new
    assert reader.new_events == () and not reader.ring_gap

    _write(telemetry, HEAD + _events(2, 3, 4) + TAIL)
    reader.poll_snapshot()
    assert [e.seq for e in reader.new_events] == [3, 4] and not reader.ring_gap

    _write(telemetry, HEAD + _events(9, 10) + TAIL)  # 5..8 fell off the ring
    reader.poll_snapshot()
    assert [e.seq for e in reader.new_events] == [9, 10] and reader.ring_gap

    _write(telemetry, HEAD.replace("ab12cd34", "newsess1") + _events(1) + TAIL)
    reader.poll_snapshot()  # new session restarts the sequence
    assert [e.seq for e in reader.new_events] == [1] and not reader.ring_gap


def test_reader_keeps_last_state_on_partial_frame_and_goes_stale(tmp_path: Path):
    telemetry = tmp_path / "telemetry.txt"
    _write(telemetry, SNAPSHOT)
    reader = TelemetryReader(telemetry, stale_after_s=12.0)
    good = reader.poll_snapshot()
    _write(telemetry, SNAPSHOT.replace("END\n", ""))
    assert reader.poll_snapshot() is good
    assert reader.last_valid is False

    _write(telemetry, SNAPSHOT)
    reader.poll_snapshot()
    old = reader.state.mtime - 60
    os.utime(telemetry, (old, old))
    reader.poll_snapshot()
    assert reader.fresh() is False


def test_path_discovery_with_fake_steam_library(tmp_path: Path):
    root = tmp_path / "Steam"
    extra = tmp_path / "SteamLibrary"
    game_dir = extra / "steamapps/common/Subnautica"
    game_dir.mkdir(parents=True)
    vdf = root / "steamapps/libraryfolders.vdf"
    vdf.parent.mkdir(parents=True)
    vdf.write_text(
        '"libraryfolders"\n{\n'
        f'    "0"\n    {{\n        "path"      "{root}"\n    }}\n'
        f'    "1"\n    {{\n        "path"      "{extra}"\n    }}\n}}\n',
        encoding="utf-8",
    )
    data = {"steam_roots": [str(root)], "game_dir_suffix": "steamapps/common/Subnautica"}
    assert _discover_game_dir({}, data) == game_dir
    assert _discover_game_dir({"game_dir": str(tmp_path / "custom")}, data) == tmp_path / "custom"

    paths = find_paths({"game_dir": str(game_dir)})
    assert paths.plugin_dir == game_dir / "BepInEx/plugins/Familiar"
    assert paths.telemetry_file == game_dir / "BepInEx/plugins/Familiar/telemetry.txt"
    override = tmp_path / "elsewhere.txt"
    assert (
        find_paths({"game_dir": str(game_dir), "telemetry_file": str(override)}).telemetry_file
        == override
    )
