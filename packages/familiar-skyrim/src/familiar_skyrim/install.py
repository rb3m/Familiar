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
    backup = None
    if destination.is_file():
        stamp = datetime.now(UTC).strftime("%Y%m%d")
        backup = destination.with_name(f"{destination.name}.bak-{stamp}")
        shutil.copy2(destination, backup)
    shutil.copy2(dll, destination)
    return InstallResult(destination=destination, backup=backup, already_installed=False)
