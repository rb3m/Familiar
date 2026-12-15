"""Shared Steam library and game-directory discovery."""

import re
from collections.abc import Iterable
from pathlib import Path


def _read_libraries(root: Path) -> list[Path]:
    try:
        text = (root / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return []
    # Current VDF uses path keys; older Steam versions use numbered string values.
    entries = re.findall(r'"(?:path|[0-9]+)"\s+"([^"\n]+)"', text)
    return [Path(value.replace("\\\\", "\\")).expanduser() for value in entries]


def steam_libraries(roots: Iterable[str | Path]) -> list[Path]:
    """Return unique Steam roots in order, followed by their extra libraries."""
    libraries = dict.fromkeys(Path(root).expanduser() for root in roots)
    for root in list(libraries):
        libraries.update(dict.fromkeys(_read_libraries(root)))
    return list(libraries)


def discover_steam_game_dir(
    steam_roots: Iterable[str | Path],
    game_dir_suffix: str | Path,
    *,
    override: str | Path | None = None,
) -> Path | None:
    """Return the expanded override or the first library containing the game."""
    if override:
        return Path(override).expanduser()
    candidates = (library / game_dir_suffix for library in steam_libraries(steam_roots))
    return next((path for path in candidates if path.is_dir()), None)
