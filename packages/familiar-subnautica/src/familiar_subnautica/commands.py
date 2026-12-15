"""CLI commands for installing and probing the Subnautica telemetry plugin."""

from argparse import ArgumentParser, Namespace
from pathlib import Path

from familiar.interfaces import PLUGIN_API_VERSION, load_data

from .install import install_plugin
from .paths import find_paths
from .telemetry import SubnauticaState, TelemetryReader

_PACKAGE_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_DLL = _PACKAGE_ROOT / "native" / "build" / "FamiliarSubnautica.dll"
_BEPINEX_URL = "https://github.com/BepInEx/BepInEx/releases (BepInEx 5.4.x, x64)"


def _subnautica_settings(config) -> dict:
    games = config.get("games", {}) if isinstance(config, dict) else getattr(config, "games", {})
    return dict((games or {}).get("subnautica", {}))


def _valid_game_dir(game_dir: Path | None, game_exe: str) -> bool:
    if not game_dir or not game_dir.is_dir():
        return False
    return (game_dir / game_exe).is_file()


def _yes(value: bool) -> str:
    return "yes" if value else "no"


def _print_state(state: SubnauticaState) -> None:
    print(
        f"Player: HP {state.hp:.0f}/{state.max_hp:.0f} ({state.hp_pct:.0f}%) "
        f"| O2 {state.o2:.0f}/{state.max_o2:.0f} ({state.o2_pct:.0f}%) "
        f"| Food {state.food:.0f} | Water {state.water:.0f}"
    )
    print(
        f"Depth: {state.depth_m:.1f} m | Biome: {state.biome or '(unknown)'} "
        f"| Underwater: {_yes(state.underwater)} | Motor: {state.motor_mode}"
    )
    print(
        f"Radiation: {state.radiation:.1f} | Infected: {_yes(state.infected)} "
        f"| Water temp: {state.temp_c:.1f} C | Day {state.day} ({state.day_fraction:.2f})"
    )
    if state.position is not None:
        x, y, z = state.position
        print(f"Position: {x:.1f}, {y:.1f}, {z:.1f}")
    else:
        print("Position: (unavailable)")
    eq = state.equipment
    print(
        f"Equipment: fins {eq.foots} | head {eq.head} | body {eq.body} "
        f"| gloves {eq.gloves} | tank {eq.tank}"
    )
    _print_vehicle(state)
    _print_cyclops(state)
    base = state.base
    print(
        f"Base/sub: inside {_yes(base.inside)} | cyclops {_yes(base.is_cyclops)} "
        f"| base {_yes(base.is_base)} | power {base.power:.0f}/{base.max_power:.0f} "
        f"| hull {base.hull_integrity:.2f} | leaking {_yes(base.leaking)}"
    )
    quiet = state.quiet
    print(
        f"Quiet: {_yes(quiet.quiet)} (paused {_yes(quiet.paused)}, PDA {_yes(quiet.pda_open)}, "
        f"subtitles {_yes(quiet.subtitles_queued)}, voice {_yes(quiet.voice_playing)})"
    )
    _print_events(state)


def _print_vehicle(state: SubnauticaState) -> None:
    vehicle = state.vehicle
    if vehicle is None:
        print("Vehicle: (none)")
        return
    print(
        f"Vehicle: {vehicle.kind} '{vehicle.name}' HP {vehicle.hp:.0f}/{vehicle.max_hp:.0f} "
        f"| power {vehicle.power:.0f}/{vehicle.max_power:.0f} | depth {vehicle.depth_m:.1f} m "
        f"(crush {vehicle.crush_depth_m:.0f} m) | docked {_yes(vehicle.docked)}"
    )


def _print_cyclops(state: SubnauticaState) -> None:
    cyclops = state.cyclops
    if cyclops is None:
        print("Cyclops: (not aboard)")
        return
    crush = f" | crush {cyclops.crush_depth_m:.0f} m" if cyclops.crush_depth_m > 0 else ""
    print(
        f"Cyclops: {cyclops.speed_mode} | silent {_yes(cyclops.silent)} "
        f"| noise {cyclops.noise:.0f} "
        f"| fires {cyclops.fires} | leaks {cyclops.leaks} "
        f"| fire suppression {_yes(cyclops.fire_suppression)} | shield {_yes(cyclops.shield)} "
        f"| sonar {_yes(cyclops.sonar)} | engine {_yes(cyclops.engine_on)}{crush}"
    )


def _print_events(state: SubnauticaState) -> None:
    if not state.events:
        print("Recent events: (none)")
        return
    print(f"Recent events ({len(state.events)}):")
    for event in state.events:
        print(f"  #{event.seq} {event.timestamp} {event.kind}: {' | '.join(event.fields)}")


class SubnauticaInstall:
    name = "subnautica-install"
    help = "Install Familiar's BepInEx telemetry plugin into Subnautica"
    api_version = PLUGIN_API_VERSION

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("--game-dir", help="Override Subnautica installation directory")
        parser.add_argument("--dll", help="Override path to the built FamiliarSubnautica.dll")

    def run(self, args: Namespace, config) -> int:
        data = load_data("familiar_subnautica", "paths").value
        settings = _subnautica_settings(config)
        if args.game_dir:
            settings["game_dir"] = args.game_dir
        paths = find_paths(settings)
        if not _valid_game_dir(paths.game_dir, data["game_exe"]):
            print(
                f"Invalid Subnautica directory ({paths.game_dir}). "
                f"Pass --game-dir pointing to the folder containing {data['game_exe']}."
            )
            return 1
        bepinex_present = (paths.game_dir / data["bepinex_core"]).is_file()
        if not bepinex_present:
            print(
                f"Warning: BepInEx not found ({data['bepinex_core']} missing in {paths.game_dir}). "
                f"The plugin will not load until BepInEx is installed: {_BEPINEX_URL}"
            )
        dll = Path(args.dll).expanduser() if args.dll else _DEFAULT_DLL
        if not dll.is_file():
            print(
                f"Plugin DLL not found at {dll}. "
                "Build it first with: python3 packages/familiar-subnautica/native/build.py"
            )
            return 1
        result = install_plugin(dll, paths.game_dir)
        if result.already_installed:
            print(f"Plugin already installed and identical: {result.destination}")
        else:
            print(f"Installed plugin: {result.destination}")
            if result.backup:
                print(f"Backed up previous DLL to: {result.backup}")
        print(
            "Under Proton, set this Steam launch option so BepInEx loads: "
            f"{data['proton_launch_option']}"
        )
        return 0


class SubnauticaProbe:
    name = "subnautica-probe"
    help = "Read and display the current Subnautica telemetry snapshot"
    api_version = PLUGIN_API_VERSION

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("--telemetry-file", help="Override path to telemetry.txt")

    def run(self, args: Namespace, config) -> int:
        data = load_data("familiar_subnautica", "paths").value
        settings = _subnautica_settings(config)
        if args.telemetry_file:
            settings["telemetry_file"] = args.telemetry_file
        target = find_paths(settings).telemetry_file
        if not target or not target.is_file():
            print(f"No telemetry file found at {target}. Load a save in Subnautica first.")
            return 1
        reader = TelemetryReader(target, stale_after_s=float(data["stale_after_s"]))
        state = reader.poll_snapshot()
        fresh = reader.fresh()
        print(f"File: {target}")
        print(f"Valid: {reader.last_valid} | Connected: {state.connected} (fresh: {fresh})")
        if not reader.last_valid or not state.connected or not fresh:
            return 1
        print(
            f"Session: {state.session_id or '(unknown)'} ({state.game_mode}) "
            f"| Format: {state.format_version}"
        )
        _print_state(state)
        return 0
