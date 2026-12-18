"""Install the FamiliarTelemetry OBSE64 plugin DLL into Oblivion Remastered."""

import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from familiar.interfaces import load_data


@dataclass(frozen=True)
class InstallResult:
    destination: Path
    backup: Path | None
    already_installed: bool


def install_plugin(dll: Path, game_dir: Path) -> InstallResult:
    data = load_data("familiar_oblivion", "paths").value
    plugin_dir = game_dir / data["plugin_dir"]
    destination = plugin_dir / data["plugin_dll"]
    source_bytes = dll.read_bytes()
    if destination.is_file() and destination.read_bytes() == source_bytes:
        return InstallResult(destination=destination, backup=None, already_installed=True)

    plugin_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=plugin_dir) as staging_dir:
        staged_dll = Path(staging_dir) / destination.name
        shutil.copy2(dll, staged_dll)
        backup = _backup_plugin(destination) if destination.is_file() else None
        staged_dll.replace(destination)
    return InstallResult(destination=destination, backup=backup, already_installed=False)


def _backup_plugin(destination: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    prefix = f"{destination.name}.bak-{stamp}"
    with destination.open("rb") as installed:
        index = 1
        while True:
            name = prefix if index == 1 else f"{prefix}-{index}"
            backup = destination.with_name(name)
            try:
                restore_point = backup.open("xb")
            except FileExistsError:
                index += 1
                continue
            break
        try:
            with restore_point:
                shutil.copyfileobj(installed, restore_point)
            shutil.copystat(destination, backup)
        except OSError:
            backup.unlink()
            raise
        return backup
