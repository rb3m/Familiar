from datetime import UTC, datetime

import pytest
from familiar_oblivion.install import install_plugin


def test_install_and_reinstall_preserve_previous_backups(tmp_path):
    dll = tmp_path / "FamiliarTelemetry.dll"
    dll.write_bytes(b"new")
    game_dir = tmp_path / "game"
    target = game_dir / "OblivionRemastered/Binaries/Win64/OBSE/Plugins/FamiliarTelemetry.dll"

    first = install_plugin(dll, game_dir)
    assert first.destination == target
    assert target.read_bytes() == b"new"
    assert first.backup is None
    assert not first.already_installed
    assert install_plugin(dll, game_dir).already_installed

    target.write_bytes(b"old")
    second = install_plugin(dll, game_dir)
    today = datetime.now(UTC).strftime("%Y%m%d")
    assert second.backup.name == f"{target.name}.bak-{today}"
    assert second.backup.read_bytes() == b"old"
    assert target.read_bytes() == b"new"

    dll.write_bytes(b"latest")
    third = install_plugin(dll, game_dir)
    assert third.backup.name == f"{target.name}.bak-{today}-2"
    assert third.backup.read_bytes() == b"new"
    assert second.backup.read_bytes() == b"old"
    assert target.read_bytes() == b"latest"


def test_missing_source_leaves_destination_untouched(tmp_path):
    dll = tmp_path / "FamiliarTelemetry.dll"
    dll.write_bytes(b"original")
    target = install_plugin(dll, tmp_path / "game").destination
    with pytest.raises(FileNotFoundError):
        install_plugin(tmp_path / "missing.dll", tmp_path / "game")
    assert target.read_bytes() == b"original"
    assert list(target.parent.iterdir()) == [target]
