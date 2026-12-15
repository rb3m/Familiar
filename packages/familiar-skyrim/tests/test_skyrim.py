"""Tests for the Skyrim Special Edition telemetry bridge (probe milestone)."""

from argparse import Namespace
from pathlib import Path

import pytest
from familiar_skyrim.commands import SkyrimProbe
from familiar_skyrim.install import install_plugin
from familiar_skyrim.paths import _discover_game_dir, find_paths
from familiar_skyrim.telemetry import TelemetryReader, parse_snapshot

SAMPLE_SNAPSHOT = """\
FORMAT|1
SESSION|a1b2c3d4
STATE|connected
PLAYER|180.5|220|85|120|110|130|24|1234|1|0|1|14.5|3
MENUS|Dialogue Menu;HUD Menu
CELL|Whiterun
WORLD|Tamriel
LOCATION|WhiterunHold
POS|1234.5|-5678.9|100.0
SKILLS|25|30|18|62|50|35|20|48|55|42|60|22|15|70|33|44|55|66
FOLLOWER|Lydia|190|220|1|0
FOLLOWER|Vigilance|50|50|0|1
END
"""

DISCONNECTED_SNAPSHOT = """\
FORMAT|1
SESSION|zzz
STATE|disconnected
END
"""

BOOK_SNAPSHOT = SAMPLE_SNAPSHOT.replace(
    "FOLLOWER|Lydia|190|220|1|0",
    "BOOK|000ED5F8|The Lusty Argonian Maid|skill:Lockpicking|1\n"
    "BOOKTEXT|<p align=\"center\"><font size='30'>The Lusty Argonian Maid</font>"
    "<br>Volume 1[pagebreak]  Act   I<br>Scene I",
).replace("MENUS|Dialogue Menu;HUD Menu", "MENUS|Book Menu;HUD Menu")


def test_parse_snapshot_connected_fields():
    state = parse_snapshot(SAMPLE_SNAPSHOT)
    assert state is not None
    assert state.connected is True
    assert state.session_id == "a1b2c3d4"
    assert state.format_version == 1
    assert state.hp == 180.5
    assert state.max_hp == 220
    assert state.hp_pct == pytest.approx(82.0, abs=0.1)
    assert state.magicka == 85
    assert state.max_magicka == 120
    assert state.stamina == 110
    assert state.max_stamina == 130
    assert state.stamina_pct == pytest.approx(84.6, abs=0.1)
    assert state.level == 24
    assert state.gold == 1234
    assert state.in_combat is True
    assert state.sneaking is False
    assert state.in_interior is True
    assert state.game_hour == 14.5
    assert state.dragon_souls == 3
    assert state.menus == ("Dialogue Menu", "HUD Menu")
    assert state.cell == "Whiterun"
    assert state.worldspace == "Tamriel"
    assert state.location == "WhiterunHold"
    assert state.position == (1234.5, -5678.9, 100.0)
    assert len(state.skills) == 18
    assert state.skills["OneHanded"] == 25
    assert state.skills["Marksman"] == 18
    assert state.skills["Enchanting"] == 66
    assert len(state.followers) == 2
    assert state.followers[0].name == "Lydia"
    assert state.followers[0].in_combat is True
    assert state.followers[0].hp_pct == pytest.approx(86.4, abs=0.1)
    assert state.followers[1].dead is True


def test_parse_snapshot_disconnected_minimal():
    state = parse_snapshot(DISCONNECTED_SNAPSHOT)
    assert state is not None
    assert state.connected is False
    assert state.session_id == "zzz"
    assert state.menus == ()
    assert state.skills == {}
    assert state.followers == ()


def test_parse_snapshot_incomplete_is_ignored():
    # Missing END.
    assert parse_snapshot(SAMPLE_SNAPSHOT.rsplit("END", 1)[0]) is None
    # Connected without PLAYER.
    assert parse_snapshot("FORMAT|1\nSESSION|x\nSTATE|connected\nEND\n") is None
    # Wrong FORMAT version.
    assert parse_snapshot(SAMPLE_SNAPSHOT.replace("FORMAT|1", "FORMAT|2")) is None
    # Missing STATE.
    assert (
        parse_snapshot(
            SAMPLE_SNAPSHOT.replace("STATE|connected\n", "").replace("STATE|connected\r\n", "")
        )
        is None
    )


def test_parse_snapshot_unknown_tags_and_menus():
    text = SAMPLE_SNAPSHOT.replace("MENUS|Dialogue Menu;HUD Menu", "FOO|bar\nMENUS|")
    state = parse_snapshot(text)
    assert state is not None
    assert state.menus == ()
    text = SAMPLE_SNAPSHOT.replace(
        "MENUS|Dialogue Menu;HUD Menu", "MENUS|MapMenu;InventoryMenu;Console"
    )
    state = parse_snapshot(text)
    assert state is not None
    assert state.menus == ("MapMenu", "InventoryMenu", "Console")


def test_parse_snapshot_optional_records_missing():
    text = "\n".join(
        line
        for line in SAMPLE_SNAPSHOT.splitlines()
        if not line.startswith(("CELL", "WORLD", "LOCATION", "POS", "FOLLOWER", "MENUS"))
    )
    state = parse_snapshot(text)
    assert state is not None
    assert state.cell == ""
    assert state.worldspace == ""
    assert state.location == ""
    assert state.position is None
    assert state.followers == ()
    assert state.menus == ()


def test_parse_snapshot_book_records_clean_markup():
    state = parse_snapshot(BOOK_SNAPSHOT)
    assert state is not None
    assert state.book is not None
    assert state.book.form_id == "000ED5F8"
    assert state.book.title == "The Lusty Argonian Maid"
    assert state.book.teaches == "skill:Lockpicking"
    assert state.book.from_world is True
    assert state.book.text == "The Lusty Argonian Maid Volume 1 Act I Scene I"


def test_parse_snapshot_book_without_booktext():
    text = "\n".join(line for line in BOOK_SNAPSHOT.splitlines() if not line.startswith("BOOKTEXT"))
    state = parse_snapshot(text)
    assert state is not None
    assert state.book is not None
    assert state.book.title == "The Lusty Argonian Maid"
    assert state.book.text == ""


def test_parse_snapshot_booktext_without_book_is_ignored():
    text = SAMPLE_SNAPSHOT.replace(
        "FOLLOWER|Lydia|190|220|1|0",
        "BOOKTEXT|<p>Some orphaned text</p>",
    )
    state = parse_snapshot(text)
    assert state is not None
    assert state.book is None
    # No BOOK record at all: book is simply absent.
    assert parse_snapshot(SAMPLE_SNAPSHOT).book is None


def test_probe_output_includes_book_line(tmp_path: Path, capsys):
    telemetry = tmp_path / "telemetry.txt"
    telemetry.write_text(BOOK_SNAPSHOT, encoding="utf-8")
    probe = SkyrimProbe()
    assert probe.run(Namespace(telemetry_file=str(telemetry)), {}) == 0
    output = capsys.readouterr().out
    assert "Book: The Lusty Argonian Maid (000ED5F8, world) | Teaches: skill:Lockpicking" in output


def test_telemetry_reader_stale_and_invalid(tmp_path: Path):
    telemetry = tmp_path / "telemetry.txt"
    telemetry.write_text(SAMPLE_SNAPSHOT, encoding="utf-8")
    reader = TelemetryReader(telemetry, stale_after_s=10.0)
    state = reader.poll_snapshot()
    assert reader.last_valid is True
    assert state.connected is True
    assert state.mtime > 0
    assert reader.fresh(now=state.mtime + 5) is True
    assert reader.fresh(now=state.mtime + 11) is False

    # A mid-write/invalid frame keeps the previous state but flags last_valid False.
    telemetry.write_text("FORMAT|1\nSTATE|connected\n", encoding="utf-8")
    state = reader.poll_snapshot()
    assert reader.last_valid is False
    assert state.connected is True

    # Missing file resets to a disconnected state.
    reader = TelemetryReader(tmp_path / "nope.txt")
    assert reader.poll_snapshot().connected is False
    assert reader.last_valid is False
    assert reader.fresh() is False


def test_install_plugin_copy_backup_idempotent(tmp_path: Path):
    dll = tmp_path / "build/FamiliarTelemetry.dll"
    dll.parent.mkdir()
    dll.write_bytes(b"payload-v1")
    game_dir = tmp_path / "game"
    game_dir.mkdir()

    result = install_plugin(dll, game_dir)
    assert result.destination == game_dir / "Data/SKSE/Plugins/FamiliarTelemetry.dll"
    assert result.destination.read_bytes() == b"payload-v1"
    assert result.backup is None
    assert result.already_installed is False

    # Identical DLL: no copy, no backup.
    again = install_plugin(dll, game_dir)
    assert again.already_installed is True
    assert again.backup is None

    # Different existing file is backed up with a UTC-date suffix.
    result.destination.write_bytes(b"old-modded")
    replaced = install_plugin(dll, game_dir)
    assert replaced.already_installed is False
    assert replaced.backup is not None
    assert replaced.backup.name.startswith("FamiliarTelemetry.dll.bak-")
    assert len(replaced.backup.name.rsplit("-", 1)[1]) == 8
    assert replaced.backup.read_bytes() == b"old-modded"
    assert replaced.destination.read_bytes() == b"payload-v1"


def test_path_discovery_with_fake_steam_library(tmp_path: Path):
    root = tmp_path / "Steam"
    extra = tmp_path / "SteamLibrary"
    game_dir = extra / "steamapps/common/Skyrim Special Edition"
    game_dir.mkdir(parents=True)
    vdf = root / "steamapps/libraryfolders.vdf"
    vdf.parent.mkdir(parents=True)
    vdf.write_text(
        '"libraryfolders"\n{\n'
        f'    "0"\n    {{\n        "path"      "{root}"\n    }}\n'
        f'    "1"\n    {{\n        "path"      "{extra}"\n    }}\n}}\n',
        encoding="utf-8",
    )
    data = {
        "steam_roots": [str(root)],
        "game_dir_suffix": "steamapps/common/Skyrim Special Edition",
    }
    assert _discover_game_dir({}, data) == game_dir
    assert _discover_game_dir({"game_dir": str(tmp_path / "custom")}, data) == tmp_path / "custom"

    paths = find_paths({"game_dir": str(game_dir)})
    assert paths.game_dir == game_dir
    assert paths.plugin_dir == game_dir / "Data/SKSE/Plugins"
    assert paths.telemetry_file == game_dir / "Data/SKSE/Plugins/Familiar/telemetry.txt"

    override = tmp_path / "elsewhere.txt"
    paths = find_paths({"game_dir": str(game_dir), "telemetry_file": str(override)})
    assert paths.telemetry_file == override


def test_probe_output_and_exit_codes(tmp_path: Path, capsys):
    telemetry = tmp_path / "telemetry.txt"
    telemetry.write_text(SAMPLE_SNAPSHOT, encoding="utf-8")
    probe = SkyrimProbe()
    assert probe.run(Namespace(telemetry_file=str(telemetry)), {}) == 0
    output = capsys.readouterr().out
    assert f"File: {telemetry}" in output
    assert "Valid: True | Connected: True (fresh: True)" in output
    assert "Lv 24" in output
    assert "HP 180/220 (82%)" in output
    assert "Gold 1234" in output
    assert "Dragon souls: 3" in output
    assert "Dialogue Menu" in output
    assert "HUD Menu" in output
    assert "Whiterun" in output
    assert "1234.5, -5678.9, 100.0" in output
    assert "OneHanded: 25" in output
    assert "Enchanting: 66" in output
    assert "Lydia" in output

    # Disconnected snapshot exits 1.
    telemetry.write_text(DISCONNECTED_SNAPSHOT, encoding="utf-8")
    assert probe.run(Namespace(telemetry_file=str(telemetry)), {}) == 1
    output = capsys.readouterr().out
    assert "Connected: False" in output

    # Invalid (mid-write) snapshot exits 1.
    telemetry.write_text("FORMAT|1\nSTATE|connected\n", encoding="utf-8")
    assert probe.run(Namespace(telemetry_file=str(telemetry)), {}) == 1
    assert "Valid: False" in capsys.readouterr().out

    # Missing file exits 1.
    assert probe.run(Namespace(telemetry_file=str(tmp_path / "gone.txt")), {}) == 1
    assert "No telemetry file found" in capsys.readouterr().out


def test_install_plugin_keeps_earlier_backup_from_same_day(tmp_path: Path):
    dll = tmp_path / "FamiliarTelemetry.dll"
    dll.write_bytes(b"new")
    game_dir = tmp_path / "game"
    target = game_dir / "Data/SKSE/Plugins/FamiliarTelemetry.dll"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"first")
    first = install_plugin(dll, game_dir)
    target.write_bytes(b"second")
    second = install_plugin(dll, game_dir)
    assert first.backup != second.backup
    assert second.backup.name.endswith("-2")
    assert first.backup.read_bytes() == b"first"
    assert second.backup.read_bytes() == b"second"
