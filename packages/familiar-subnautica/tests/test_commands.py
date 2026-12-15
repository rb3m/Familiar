"""CLI command tests for Subnautica install and probe."""

import os
from argparse import Namespace
from pathlib import Path

import pytest
from familiar_subnautica.commands import SubnauticaInstall, SubnauticaProbe

SNAPSHOT = """\
FORMAT|1
SESSION|ab12cd34|2026-12-15T10:00:00.000Z|Survival
PLAYER|80|100|45|90|60|55|123.4|Kelp Forest|1|Dive|0|0|18.5|3|0.25
POS|10.5|-123.4|-50
EQUIP|Fins|None|Rebreather|None|Tank
VEHICLE|none
BASE|0|0|0|0|0|0|0
QUIET|0|0|0|0
EVENT|1|2026-12-15T10:00:01.000Z|scan|Peeper|Peeper|0|0|1
END
"""


def _install_args(game_dir: Path, dll: Path) -> Namespace:
    return Namespace(game_dir=str(game_dir), dll=str(dll))


def _game(tmp_path: Path, *, bepinex: bool) -> Path:
    game = tmp_path / "Subnautica"
    game.mkdir()
    (game / "Subnautica.exe").write_bytes(b"exe")
    if bepinex:
        core = game / "BepInEx/core"
        core.mkdir(parents=True)
        (core / "BepInEx.dll").write_bytes(b"bie")
    return game


def _dll(tmp_path: Path) -> Path:
    dll = tmp_path / "FamiliarSubnautica.dll"
    dll.write_bytes(b"payload")
    return dll


def test_install_rejects_bad_game_dir_and_missing_dll(tmp_path: Path, capsys):
    command = SubnauticaInstall()
    assert command.run(_install_args(tmp_path / "nope", _dll(tmp_path)), {}) == 1
    assert "Invalid Subnautica directory" in capsys.readouterr().out
    game = _game(tmp_path, bepinex=True)
    assert command.run(_install_args(game, tmp_path / "missing.dll"), {}) == 1
    assert "Plugin DLL not found" in capsys.readouterr().out


def test_install_warns_without_bepinex_but_installs(tmp_path: Path, capsys):
    game = _game(tmp_path, bepinex=False)
    assert SubnauticaInstall().run(_install_args(game, _dll(tmp_path)), {}) == 0
    out = capsys.readouterr().out
    assert "Warning: BepInEx not found" in out
    assert (game / "BepInEx/plugins/Familiar/FamiliarSubnautica.dll").read_bytes() == b"payload"
    assert 'WINEDLLOVERRIDES="winhttp=n,b" %command%' in out


def test_install_with_bepinex_has_no_warning_and_is_idempotent(tmp_path: Path, capsys):
    game = _game(tmp_path, bepinex=True)
    dll = _dll(tmp_path)
    assert SubnauticaInstall().run(_install_args(game, dll), {}) == 0
    assert "Warning" not in capsys.readouterr().out
    assert SubnauticaInstall().run(_install_args(game, dll), {}) == 0
    assert "already installed" in capsys.readouterr().out


def test_probe_output_and_exit_codes(tmp_path: Path, capsys):
    telemetry = tmp_path / "telemetry.txt"
    probe = SubnauticaProbe()
    args = Namespace(telemetry_file=str(telemetry))
    assert probe.run(args, {}) == 1
    assert "No telemetry file found" in capsys.readouterr().out

    telemetry.write_text(SNAPSHOT, encoding="utf-8")
    assert probe.run(args, {}) == 0
    out = capsys.readouterr().out
    for expected in (
        "Kelp Forest",
        "HP 80/100",
        "Depth: 123.4 m",
        "fins Fins",
        "Vehicle: (none)",
        "Cyclops: (not aboard)",
        "#1 2026-12-15T10:00:01.000Z scan: Peeper | Peeper | 0 | 0 | 1",
    ):
        assert expected in out

    old = telemetry.stat().st_mtime - 120
    os.utime(telemetry, (old, old))
    assert probe.run(args, {}) == 1
    assert "fresh: False" in capsys.readouterr().out

    telemetry.write_text(SNAPSHOT.replace("END\n", ""), encoding="utf-8")
    assert probe.run(args, {}) == 1
    assert "Valid: False" in capsys.readouterr().out


@pytest.mark.parametrize(("suffix", "crush_display"), [("", ""), ("|900", " | crush 900 m")])
def test_probe_cyclops_crush_depth(tmp_path: Path, capsys, suffix: str, crush_display: str):
    telemetry = tmp_path / "telemetry.txt"
    snapshot = SNAPSHOT.replace(
        "VEHICLE|none\n", f"VEHICLE|none\nCYCLOPS|Standard|1|35|2|3|0|1|1|1{suffix}\n"
    )
    telemetry.write_text(snapshot.replace("|Survival\n", "|None\n"), encoding="utf-8")

    assert SubnauticaProbe().run(Namespace(telemetry_file=str(telemetry)), {}) == 0
    out = capsys.readouterr().out
    assert "Session: ab12cd34 (Survival)" in out
    cyclops_line = next(line for line in out.splitlines() if line.startswith("Cyclops: "))
    assert cyclops_line.endswith(f"| engine yes{crush_display}")
