"""CLI commands for installing and probing the Fallout: New Vegas telemetry bridge."""

from argparse import ArgumentParser, Namespace
from pathlib import Path

from familiar.interfaces import PLUGIN_API_VERSION

from .geo import MarkerMap
from .paths import find_paths
from .script import install_scripts
from .telemetry import TelemetryReader


def _fnv_settings(config) -> dict:
    games = config.get("games", {}) if isinstance(config, dict) else getattr(config, "games", {})
    return dict((games or {}).get("fnv", {}))


def _valid_game_dir(game_dir: Path | None) -> bool:
    if not game_dir or not game_dir.is_dir():
        return False
    return (game_dir / "FalloutNV.exe").is_file()


class FnvInstall:
    name = "fnv-install"
    help = "Install Familiar's JIP LN NVSE telemetry scripts into Fallout: New Vegas"
    api_version = PLUGIN_API_VERSION

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--game-dir",
            help="Override Fallout: New Vegas installation directory",
        )

    def run(self, args: Namespace, config) -> int:
        settings = _fnv_settings(config)
        if args.game_dir:
            settings["game_dir"] = args.game_dir
        paths = find_paths(settings)
        if not _valid_game_dir(paths.game_dir) or not paths.scripts_dir:
            print(
                f"Invalid Fallout: New Vegas directory ({paths.game_dir}). "
                "Pass --game-dir pointing to the folder containing FalloutNV.exe."
            )
            return 1
        written, backups = install_scripts(paths.scripts_dir, paths.udf_dir)
        print(f"Installed {len(written)} script/UDF file(s):")
        for path in written:
            print(f"  - {path}")
        if backups:
            print(f"Backed up {len(backups)} existing script(s) as *.bak-YYYYMMDD.")
        return 0


class FnvProbe:
    name = "fnv-probe"
    help = "Read and display the current Fallout: New Vegas telemetry snapshot"
    api_version = PLUGIN_API_VERSION

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--telemetry-file",
            help="Override path to familiar_telemetry.txt",
        )

    def run(self, args: Namespace, config) -> int:
        settings = _fnv_settings(config)
        if args.telemetry_file:
            settings["telemetry_file"] = args.telemetry_file
        paths = find_paths(settings)
        target = (
            Path(args.telemetry_file).expanduser() if args.telemetry_file else paths.telemetry_file
        )
        if not target or not target.is_file():
            print(f"No telemetry file found at {target}. Load a save in Fallout: New Vegas first.")
            return 1
        reader = TelemetryReader(target, paths.events_file, markers_file=paths.markers_file)
        state = reader.poll_snapshot()
        fresh = reader.fresh()
        print(f"File: {target}")
        print(f"Valid: {reader.last_valid} | Connected: {state.connected} (fresh: {fresh})")
        if not reader.last_valid or not state.connected or not fresh:
            return 1
        print(f"Location: {MarkerMap().describe(state)}")
        if state.markers_loaded:
            print(f"Map markers: {len(state.markers)}")
        if not state.markers_loaded and paths.markers_file and paths.markers_file.is_file():
            print("Map markers unavailable for this snapshot.")
        print(
            f"Courier: Lv {state.level} | HP {state.hp:.0f}/{state.max_hp:.0f} "
            f"({state.hp_pct:.0f}%) | Rads {state.rads:.0f} | Caps {state.caps} "
            f"| Menu {state.menu_mode}"
        )
        print(
            f"Active quest: {state.active_quest or '(none)'} "
            f"| Quests done: {state.quests_completed}"
        )
        print(f"Weapon: {state.weapon or '(none)'} | Radio: {state.radio or '(off)'}")
        if state.party:
            print("Party: " + ", ".join(f"{m.name} ({m.hp_pct:.0f}%)" for m in state.party))
        if state.factions:
            print(
                "Factions: " + ", ".join(f"{f.name}={f.label} [{f.stance}]" for f in state.factions)
            )
        return 0
