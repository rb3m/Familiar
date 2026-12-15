"""Install tests for the Subnautica BepInEx plugin."""

from pathlib import Path

from familiar_subnautica.install import install_plugin


def _dll(tmp_path: Path, payload: bytes) -> Path:
    dll = tmp_path / "build/FamiliarSubnautica.dll"
    dll.parent.mkdir(exist_ok=True)
    dll.write_bytes(payload)
    return dll


def test_install_copy_backup_idempotent(tmp_path: Path):
    dll = _dll(tmp_path, b"payload-v1")
    game_dir = tmp_path / "game"
    game_dir.mkdir()

    result = install_plugin(dll, game_dir)
    assert result.destination == game_dir / "BepInEx/plugins/Familiar/FamiliarSubnautica.dll"
    assert result.destination.read_bytes() == b"payload-v1"
    assert result.backup is None
    assert result.already_installed is False

    again = install_plugin(dll, game_dir)
    assert again.already_installed is True
    assert again.backup is None

    result.destination.write_bytes(b"old")
    replaced = install_plugin(dll, game_dir)
    assert replaced.backup is not None
    assert replaced.backup.name.startswith("FamiliarSubnautica.dll.bak-")
    assert len(replaced.backup.name.rsplit("-", 1)[1]) == 8
    assert replaced.backup.read_bytes() == b"old"
    assert replaced.destination.read_bytes() == b"payload-v1"


def test_install_keeps_earlier_backup_from_same_day(tmp_path: Path):
    game_dir = tmp_path / "game"
    game_dir.mkdir()
    install_plugin(_dll(tmp_path, b"v1"), game_dir)
    destination = game_dir / "BepInEx/plugins/Familiar/FamiliarSubnautica.dll"
    destination.write_bytes(b"old-1")
    first = install_plugin(_dll(tmp_path, b"v2"), game_dir)
    destination.write_bytes(b"old-2")
    second = install_plugin(_dll(tmp_path, b"v3"), game_dir)
    assert first.backup != second.backup
    assert first.backup.read_bytes() == b"old-1"
    assert second.backup.read_bytes() == b"old-2"
