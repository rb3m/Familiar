"""CLI commands for installing and probing the Oblivion Remastered telemetry plugin."""

from argparse import ArgumentParser, Namespace
from pathlib import Path

from familiar.interfaces import PLUGIN_API_VERSION, load_data

from .install import install_plugin
from .paths import find_paths
from .telemetry import OblivionState, TelemetryReader

_PACKAGE_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_DLL = _PACKAGE_ROOT / "native" / "build" / "FamiliarTelemetry.dll"


def _oblivion_settings(config) -> dict:
    games = config.get("games", {}) if isinstance(config, dict) else getattr(config, "games", {})
    return dict((games or {}).get("oblivion", {}))


def _valid_game_dir(game_dir: Path | None, game_exe: str) -> bool:
    if not game_dir or not game_dir.is_dir():
        return False
    return (game_dir / game_exe).is_file()


def _print_state(state: OblivionState) -> None:
    print(
        f"Hero of Kvatch: Lv {state.level} | HP {state.hp:g}/{state.max_hp:g} "
        f"({state.hp_pct:.0f}%) | Magicka {state.magicka:g}/{state.max_magicka:g} "
        f"({state.magicka_pct:.0f}%) | Fatigue {state.fatigue:g}/{state.max_fatigue:g} "
        f"({state.fatigue_pct:.0f}%) | Gold {state.gold}"
    )
    print(f"Fame: {state.fame} | Infamy: {state.infamy} | Bounty: {state.bounty}")
    flags = {
        "Combat": state.in_combat,
        "Sneaking": state.sneaking,
        "Interior": state.in_interior,
        "Ready to level": state.ready_to_level,
        "Shivering Isles": state.in_se_world,
        "Over-encumbered": state.over_encumbered,
        "Riding a horse": state.riding_horse,
        "Sleeping": state.sleeping,
    }
    print(" | ".join(f"{label}: {'yes' if value else 'no'}" for label, value in flags.items()))
    print(f"Game hour: {state.game_hour:.2f} | Menu mode: {state.menu_mode}")
    print(f"Open menus: {', '.join(state.menus) or '(none)'}")
    if state.book is not None:
        book = state.book
        print(f"Book: {book.title} ({book.form_id})")
    if state.persuasion is not None:
        persuasion = state.persuasion
        print(
            f"Persuasion: {persuasion.npc} ({persuasion.delta:+g} disposition, "
            f"now {persuasion.disposition})"
        )
    print(
        f"Cell: {state.cell or '(unnamed)'} | Worldspace: {state.worldspace or '(none)'} "
        f"| Region: {state.region or '(none)'}"
    )
    if state.position is None:
        print("Position: (unavailable)")
    else:
        x, y, z = state.position
        print(f"Position: {x:.1f}, {y:.1f}, {z:.1f}")
    for heading, values in (("Attributes", state.attributes), ("Skills", state.skills)):
        print(f"{heading}:")
        for key, value in values.items():
            print(f"  {key}: {value:g}")
    print(
        f"Days passed: {state.days_passed} | Oblivion gates shut: {state.oblivion_gates_shut} "
        f"| Quests completed: {state.quests_completed} | Murders: {state.murders}"
    )


class OblivionInstall:
    name = "oblivion-install"
    help = "Install Familiar's OBSE64 telemetry plugin into Oblivion Remastered"
    api_version = PLUGIN_API_VERSION

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--game-dir",
            help="Override Oblivion Remastered installation directory",
        )
        parser.add_argument(
            "--dll",
            help="Override path to the built FamiliarTelemetry.dll",
        )

    def run(self, args: Namespace, config) -> int:
        data = load_data("familiar_oblivion", "paths").value
        settings = _oblivion_settings(config)
        if args.game_dir:
            settings["game_dir"] = args.game_dir
        paths = find_paths(settings)
        if not _valid_game_dir(paths.game_dir, data["game_exe"]):
            print(
                f"Invalid Oblivion Remastered directory ({paths.game_dir}). "
                f"Pass --game-dir pointing to the folder containing {data['game_exe']}."
            )
            return 1
        if not (paths.game_dir / data["obse_loader"]).is_file():
            print(
                f"OBSE64 not found ({data['obse_loader']} missing in {paths.game_dir}). "
                "Install OBSE64 for Oblivion Remastered first."
            )
            return 1
        dll = Path(args.dll).expanduser() if args.dll else _DEFAULT_DLL
        if not dll.is_file():
            print(
                f"Plugin DLL not found at {dll}. "
                "Build it first with: python3 packages/familiar-oblivion/native/build.py"
            )
            return 1
        try:
            result = install_plugin(dll, paths.game_dir)
        except OSError as error:
            print(f"Could not install the plugin: {error}")
            return 1
        if result.already_installed:
            print(f"Plugin already installed and identical: {result.destination}")
            return 0
        print(f"Installed plugin: {result.destination}")
        if result.backup:
            print(f"Backed up previous DLL to: {result.backup}")
        return 0


class OblivionProbe:
    name = "oblivion-probe"
    help = "Read and display the current Oblivion Remastered telemetry snapshot"
    api_version = PLUGIN_API_VERSION

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--telemetry-file",
            help="Override path to telemetry.txt",
        )

    def run(self, args: Namespace, config) -> int:
        data = load_data("familiar_oblivion", "paths").value
        settings = _oblivion_settings(config)
        if args.telemetry_file:
            settings["telemetry_file"] = args.telemetry_file
        paths = find_paths(settings)
        target = paths.telemetry_file
        if not target or not target.is_file():
            print(
                f"No telemetry file found at {target}. "
                "Launch Oblivion Remastered through OBSE64 first."
            )
            return 1
        reader = TelemetryReader(target, stale_after_s=float(data["stale_after_s"]))
        state = reader.poll_snapshot()
        fresh = reader.fresh()
        print(f"File: {target}")
        print(f"Valid: {reader.last_valid} | Connected: {state.connected} (fresh: {fresh})")
        if not reader.last_valid:
            return 1
        if not state.connected:
            print("The plugin is loaded on the title screen. No save is loaded yet.")
            return 1
        if not fresh:
            print("The connected snapshot is stale.")
        print(f"Session: {state.session_id or '(unknown)'} | Format: {state.format_version}")
        _print_state(state)
        return 0 if fresh else 1
