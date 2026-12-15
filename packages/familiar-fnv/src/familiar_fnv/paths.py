"""Rescannable Steam/Proton path discovery for Fallout: New Vegas."""

from dataclasses import dataclass
from pathlib import Path

from familiar.interfaces import discover_steam_game_dir, load_data


@dataclass(frozen=True)
class FnvPaths:
    game_dir: Path | None = None
    scripts_dir: Path | None = None
    udf_dir: Path | None = None
    telemetry_file: Path | None = None
    events_file: Path | None = None
    markers_file: Path | None = None


def find_paths(settings: dict) -> FnvPaths:
    data = load_data("familiar_fnv", "paths").value
    game_dir = discover_steam_game_dir(
        data["steam_roots"], data["game_dir_suffix"], override=settings.get("game_dir")
    )
    telemetry_override = settings.get("telemetry_file")
    events_override = settings.get("events_file")
    scripts_dir = game_dir / data["scripts_rel_dir"] if game_dir else None
    udf_dir = game_dir / data["udf_rel_dir"] if game_dir else None
    telemetry_file = (
        Path(telemetry_override).expanduser()
        if telemetry_override
        else (game_dir / data["telemetry_filename"] if game_dir else None)
    )
    events_file = (
        Path(events_override).expanduser()
        if events_override
        else (game_dir / data["events_filename"] if game_dir else None)
    )
    markers_filename = load_data("familiar_fnv", "markers").value["markers_filename"]
    markers_file = telemetry_file.with_name(markers_filename) if telemetry_file else None
    return FnvPaths(
        game_dir=game_dir,
        scripts_dir=scripts_dir,
        udf_dir=udf_dir,
        telemetry_file=telemetry_file,
        events_file=events_file,
        markers_file=markers_file,
    )
