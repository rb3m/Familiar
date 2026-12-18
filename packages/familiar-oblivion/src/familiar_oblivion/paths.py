"""Rescannable Steam/Proton path discovery for Oblivion Remastered."""

from dataclasses import dataclass
from pathlib import Path

from familiar.interfaces import discover_steam_game_dir, load_data


@dataclass(frozen=True)
class OblivionPaths:
    game_dir: Path | None = None
    plugin_dir: Path | None = None
    telemetry_file: Path | None = None


def _discover_game_dir(settings: dict, data: dict) -> Path | None:
    return discover_steam_game_dir(
        data["steam_roots"], data["game_dir_suffix"], override=settings.get("game_dir")
    )


def find_paths(settings: dict) -> OblivionPaths:
    data = load_data("familiar_oblivion", "paths").value
    game_dir = _discover_game_dir(settings, data)
    telemetry_override = settings.get("telemetry_file")
    telemetry_file = (
        Path(telemetry_override).expanduser()
        if telemetry_override
        else (game_dir / data["telemetry_rel_path"] if game_dir else None)
    )
    return OblivionPaths(
        game_dir=game_dir,
        plugin_dir=game_dir / data["plugin_dir"] if game_dir else None,
        telemetry_file=telemetry_file,
    )
