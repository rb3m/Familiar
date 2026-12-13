"""Rescannable Steam/Proton path discovery for Fallout: New Vegas."""

import re
from dataclasses import dataclass
from itertools import chain
from pathlib import Path

from familiar.interfaces import load_data


@dataclass(frozen=True)
class FnvPaths:
    game_dir: Path | None = None
    scripts_dir: Path | None = None
    udf_dir: Path | None = None
    telemetry_file: Path | None = None
    events_file: Path | None = None
    markers_file: Path | None = None


def _libraries(root: Path) -> list[Path]:
    try:
        text = (root / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return []
    entries = re.findall(r'"(?:path|[0-9]+)"\s+"([^"\n]+)"', text)
    return [Path(value.replace("\\\\", "\\")).expanduser() for value in entries]


def _discover_game_dir(settings: dict, data: dict) -> Path | None:
    if settings.get("game_dir"):
        return Path(settings["game_dir"]).expanduser()
    roots = [Path(value).expanduser() for value in data["steam_roots"]]
    libraries = list(dict.fromkeys(chain(roots, chain.from_iterable(map(_libraries, roots)))))
    suffix = Path(data["game_dir_suffix"])
    return next((lib / suffix for lib in libraries if (lib / suffix).is_dir()), None)


def find_paths(settings: dict) -> FnvPaths:
    data = load_data("familiar_fnv", "paths").value
    game_dir = _discover_game_dir(settings, data)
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
