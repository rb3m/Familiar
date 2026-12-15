"""Rescannable Steam/Proton path discovery for Subnautica."""

import re
from dataclasses import dataclass
from itertools import chain
from pathlib import Path

from familiar.interfaces import load_data


@dataclass(frozen=True)
class SubnauticaPaths:
    game_dir: Path | None = None
    plugin_dir: Path | None = None
    telemetry_file: Path | None = None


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


def find_paths(settings: dict) -> SubnauticaPaths:
    data = load_data("familiar_subnautica", "paths").value
    game_dir = _discover_game_dir(settings, data)
    telemetry_override = settings.get("telemetry_file")
    telemetry_file = (
        Path(telemetry_override).expanduser()
        if telemetry_override
        else (game_dir / data["telemetry_rel_path"] if game_dir else None)
    )
    return SubnauticaPaths(
        game_dir=game_dir,
        plugin_dir=game_dir / data["plugin_dir"] if game_dir else None,
        telemetry_file=telemetry_file,
    )
