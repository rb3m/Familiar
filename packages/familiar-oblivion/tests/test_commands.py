import os
import time
from argparse import ArgumentParser

from familiar_oblivion.commands import OblivionInstall, OblivionProbe


def test_install_cli_checks_game_loader_and_dll(tmp_path, capsys):
    command = OblivionInstall()
    parser = ArgumentParser()
    command.add_arguments(parser)
    dll = tmp_path / "FamiliarTelemetry.dll"
    args = parser.parse_args(["--game-dir", str(tmp_path), "--dll", str(dll)])

    assert command.run(args, {}) == 1
    assert "Invalid Oblivion Remastered directory" in capsys.readouterr().out
    bin_dir = tmp_path / "OblivionRemastered/Binaries/Win64"
    bin_dir.mkdir(parents=True)
    (bin_dir / "OblivionRemastered-Win64-Shipping.exe").touch()
    assert command.run(args, {}) == 1
    assert "OBSE64 not found" in capsys.readouterr().out
    (bin_dir / "obse64_loader.exe").touch()
    assert command.run(args, {}) == 1
    assert "Plugin DLL not found" in capsys.readouterr().out
    dll.write_bytes(b"plugin fixture")
    assert command.run(args, {}) == 0
    assert "Installed plugin" in capsys.readouterr().out
    assert (bin_dir / "OBSE/Plugins/FamiliarTelemetry.dll").read_bytes() == b"plugin fixture"


def test_probe_cli_snapshot_statuses(tmp_path, capsys):
    command = OblivionProbe()
    parser = ArgumentParser()
    command.add_arguments(parser)
    file = tmp_path / "telemetry.txt"
    args = parser.parse_args(["--telemetry-file", str(file)])
    assert command.run(args, {}) == 1
    assert "No telemetry file found" in capsys.readouterr().out

    file.write_text("FORMAT|1\nSTATE|connected\n", encoding="utf-8")
    assert command.run(args, {}) == 1
    assert "Valid: False" in capsys.readouterr().out

    file.write_text("FORMAT|1\nSTATE|disconnected\nEND\n", encoding="utf-8")
    assert command.run(args, {}) == 1
    output = capsys.readouterr().out
    assert "Valid: True | Connected: False (fresh: False)" in output
    assert "title screen" in output and "No save" in output

    file.write_text(
        "FORMAT|1\nSTATE|connected\n"
        "PLAYER|80|100|10|20|40|80|24|1234|1|0|1|14.5|12|7|50|1|0|1|0|1\n"
        "MENUS|1|MapMenu\nCELL|Market District\nWORLD|Tamriel\nREGION|Heartlands\n"
        "POS|100|-50|25\nATTRIBUTES|30|31|32|33|34|35|36|37\n"
        "SKILLS|20|21|22|23|24|25|26|27|28|29|30|31|32|33|34|35|36|37|38|39|40\n"
        "STATS|5|2|8|1\nEND\n",
        encoding="utf-8",
    )
    assert command.run(args, {}) == 0
    output = capsys.readouterr().out
    for value in (
        f"File: {file}",
        "Valid: True | Connected: True (fresh: True)",
        "Hero of Kvatch: Lv 24",
        "HP 80/100 (80%)",
        "Magicka 10/20 (50%)",
        "Fatigue 40/80 (50%)",
        "Gold 1234",
        "Fame: 12",
        "Infamy: 7",
        "Bounty: 50",
        "Ready to level: yes",
        "Menu mode: 1",
        "Open menus: MapMenu",
        "Cell: Market District",
        "Worldspace: Tamriel",
        "Region: Heartlands",
        "Position: 100.0, -50.0, 25.0",
        "strength: 30",
        "armorer: 20",
        "speechcraft: 40",
        "Days passed: 5",
        "Oblivion gates shut: 2",
        "Quests completed: 8",
        "Murders: 1",
    ):
        assert value in output

    past = time.time() - 60
    os.utime(file, (past, past))
    assert command.run(args, {}) == 1
    assert "Connected: True (fresh: False)" in capsys.readouterr().out
