"""CLI commands for installing and probing the Skyrim Special Edition telemetry plugin."""

from argparse import ArgumentParser, Namespace
from pathlib import Path

from familiar.interfaces import PLUGIN_API_VERSION, load_data

from .install import install_plugin
from .paths import find_paths
from .telemetry import SkyrimState, TelemetryReader

_PACKAGE_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_DLL = _PACKAGE_ROOT / "native" / "build" / "FamiliarTelemetry.dll"


def _skyrim_settings(config) -> dict:
    games = config.get("games", {}) if isinstance(config, dict) else getattr(config, "games", {})
    return dict((games or {}).get("skyrim", {}))


def _valid_game_dir(game_dir: Path | None, game_exe: str) -> bool:
    if not game_dir or not game_dir.is_dir():
        return False
    return (game_dir / game_exe).is_file()


def _print_state(state: SkyrimState) -> None:
    print(
        f"Dragonborn: Lv {state.level} | HP {state.hp:.0f}/{state.max_hp:.0f} "
        f"({state.hp_pct:.0f}%) | Magicka {state.magicka:.0f}/{state.max_magicka:.0f} "
        f"({state.magicka_pct:.0f}%) | Stamina {state.stamina:.0f}/{state.max_stamina:.0f} "
        f"({state.stamina_pct:.0f}%) | Gold {state.gold}"
    )
    print(
        f"Combat: {'yes' if state.in_combat else 'no'} "
        f"| Sneaking: {'yes' if state.sneaking else 'no'} "
        f"| Interior: {'yes' if state.in_interior else 'no'} "
        f"| Game hour: {state.game_hour:.2f} | Dragon souls: {state.dragon_souls}"
    )
    print(f"Open menus: {', '.join(state.menus) if state.menus else '(none)'}")
    if state.book is not None:
        book = state.book
        teaches = f" | Teaches: {book.teaches}" if book.teaches else ""
        origin = "world" if book.from_world else "inventory"
        print(f"Book: {book.title} ({book.form_id}, {origin}){teaches}")
    print(
        f"Cell: {state.cell or '(unnamed)'} | Worldspace: {state.worldspace or '(interior)'} "
        f"| Location: {state.location or '(none)'}"
    )
    if state.position is not None:
        x, y, z = state.position
        print(f"Position: {x:.1f}, {y:.1f}, {z:.1f}")
    else:
        print("Position: (unavailable)")
    print("Skills:")
    for key, value in state.skills.items():
        print(f"  {key}: {value:.0f}")
    if state.followers:
        for follower in state.followers:
            flags = []
            if follower.in_combat:
                flags.append("in combat")
            if follower.dead:
                flags.append("dead")
            suffix = f" [{', '.join(flags)}]" if flags else ""
            print(
                f"Follower: {follower.name} HP {follower.hp:.0f}/{follower.max_hp:.0f} "
                f"({follower.hp_pct:.0f}%){suffix}"
            )
    else:
        print("Followers: (none)")


class SkyrimInstall:
    name = "skyrim-install"
    help = "Install Familiar's SKSE telemetry plugin into Skyrim Special Edition"
    api_version = PLUGIN_API_VERSION

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--game-dir",
            help="Override Skyrim Special Edition installation directory",
        )
        parser.add_argument(
            "--dll",
            help="Override path to the built FamiliarTelemetry.dll",
        )

    def run(self, args: Namespace, config) -> int:
        data = load_data("familiar_skyrim", "paths").value
        settings = _skyrim_settings(config)
        if args.game_dir:
            settings["game_dir"] = args.game_dir
        paths = find_paths(settings)
        if not _valid_game_dir(paths.game_dir, data["game_exe"]):
            print(
                f"Invalid Skyrim Special Edition directory ({paths.game_dir}). "
                f"Pass --game-dir pointing to the folder containing {data['game_exe']}."
            )
            return 1
        if not (paths.game_dir / data["skse_loader"]).is_file():
            print(
                f"SKSE64 not found ({data['skse_loader']} missing in {paths.game_dir}). "
                "Install SKSE64 from https://skse.silverlock.org first."
            )
            return 1
        dll = Path(args.dll).expanduser() if args.dll else _DEFAULT_DLL
        if not dll.is_file():
            print(
                f"Plugin DLL not found at {dll}. "
                "Build it first with: python3 packages/familiar-skyrim/native/build.py"
            )
            return 1
        result = install_plugin(dll, paths.game_dir)
        if result.already_installed:
            print(f"Plugin already installed and identical: {result.destination}")
            return 0
        print(f"Installed plugin: {result.destination}")
        if result.backup:
            print(f"Backed up previous DLL to: {result.backup}")
        return 0


class SkyrimProbe:
    name = "skyrim-probe"
    help = "Read and display the current Skyrim Special Edition telemetry snapshot"
    api_version = PLUGIN_API_VERSION

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--telemetry-file",
            help="Override path to telemetry.txt",
        )

    def run(self, args: Namespace, config) -> int:
        data = load_data("familiar_skyrim", "paths").value
        settings = _skyrim_settings(config)
        if args.telemetry_file:
            settings["telemetry_file"] = args.telemetry_file
        paths = find_paths(settings)
        target = paths.telemetry_file
        if not target or not target.is_file():
            print(
                f"No telemetry file found at {target}. Load a save in Skyrim Special Edition first."
            )
            return 1
        reader = TelemetryReader(target, stale_after_s=float(data["stale_after_s"]))
        state = reader.poll_snapshot()
        fresh = reader.fresh()
        print(f"File: {target}")
        print(f"Valid: {reader.last_valid} | Connected: {state.connected} (fresh: {fresh})")
        if not reader.last_valid or not state.connected or not fresh:
            return 1
        print(f"Session: {state.session_id or '(unknown)'} | Format: {state.format_version}")
        _print_state(state)
        return 0
