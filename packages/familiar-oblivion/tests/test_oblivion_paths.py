from familiar.interfaces import load_data
from familiar_oblivion.paths import _discover_game_dir, find_paths


def test_discovery_rescans_extra_steam_library(tmp_path):
    root = tmp_path / "Steam"
    extra = tmp_path / "SteamLibrary"
    data = dict(load_data("familiar_oblivion", "paths").value, steam_roots=[root])
    assert _discover_game_dir({}, data) is None
    game_dir = extra / "steamapps/common/Oblivion Remastered"
    game_dir.mkdir(parents=True)
    vdf = root / "steamapps/libraryfolders.vdf"
    vdf.parent.mkdir(parents=True)
    vdf.write_text(f'"libraryfolders" {{ "1" {{ "path" "{extra}" }} }}', encoding="utf-8")
    assert _discover_game_dir({}, data) == game_dir


def test_path_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    paths = find_paths({"game_dir": "~/game"})
    assert paths.game_dir == tmp_path / "game"
    assert paths.plugin_dir == paths.game_dir / "OblivionRemastered/Binaries/Win64/OBSE/Plugins"
    assert paths.telemetry_file == paths.plugin_dir / "Familiar/telemetry.txt"

    paths = find_paths({"telemetry_file": "~/custom.txt"})
    assert paths.game_dir is None
    assert paths.plugin_dir is None
    assert paths.telemetry_file == tmp_path / "custom.txt"
