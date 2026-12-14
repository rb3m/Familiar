"""Install the FamiliarTelemetry SKSE plugin DLL into Skyrim Special Edition."""

import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from familiar.interfaces import load_data


@dataclass(frozen=True)
class InstallResult:
    destination: Path
    backup: Path | None
    already_installed: bool


def install_plugin(dll: Path, game_dir: Path) -> InstallResult:
    data = load_data("familiar_skyrim", "paths").value
    plugin_dir = game_dir / data["plugin_dir"]
    plugin_dir.mkdir(parents=True, exist_ok=True)
    destination = plugin_dir / data["plugin_dll"]
    source_bytes = dll.read_bytes()
    if destination.is_file() and destination.read_bytes() == source_bytes:
        return InstallResult(destination=destination, backup=None, already_installed=True)
    backup = _free_backup_path(destination) if destination.is_file() else None
    if backup is not None:
        shutil.copy2(destination, backup)
    shutil.copy2(dll, destination)
    return InstallResult(destination=destination, backup=backup, already_installed=False)


def _free_backup_path(destination: Path) -> Path:
    """Never overwrite an earlier restore point: a second install today gets .bak-DATE-2."""
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    candidate = destination.with_name(f"{destination.name}.bak-{stamp}")
    suffix = 2
    while candidate.exists():
        candidate = destination.with_name(f"{destination.name}.bak-{stamp}-{suffix}")
        suffix += 1
    return candidate
