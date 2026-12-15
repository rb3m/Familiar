from pathlib import Path

import pytest
from familiar.interfaces import discover_steam_game_dir, steam_libraries


def _write_library_file(root: Path, contents: str) -> None:
    vdf = root / "steamapps/libraryfolders.vdf"
    vdf.parent.mkdir(parents=True, exist_ok=True)
    vdf.write_text(contents, encoding="utf-8")


def test_missing_vdf_keeps_roots(tmp_path):
    assert steam_libraries([tmp_path]) == [tmp_path]


def test_malformed_vdf_keeps_roots(tmp_path):
    _write_library_file(tmp_path, '"libraryfolders" { "path" "/unterminated\n')
    assert steam_libraries([tmp_path]) == [tmp_path]


@pytest.mark.parametrize("is_directory", [False, True], ids=["invalid-utf8", "unreadable"])
def test_unreadable_vdf_keeps_roots(tmp_path, is_directory):
    vdf = tmp_path / "steamapps/libraryfolders.vdf"
    vdf.parent.mkdir()
    if is_directory:
        vdf.mkdir()
    else:
        vdf.write_bytes(b"\xff")
    assert steam_libraries([tmp_path]) == [tmp_path]


def test_libraries_are_deduplicated_with_configured_roots_first(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    extra = tmp_path / "extra library"
    last = tmp_path / "last"
    _write_library_file(first, f'"libraryfolders" {{ "0" {{ "path" "{extra}" }} }}')
    _write_library_file(second, f'"0" "{second}"\n"1" "{extra}"\n"2" "{last}"')
    roots = iter([str(first), second, first])
    assert steam_libraries(roots) == [first, second, extra, last]


def test_windows_paths_are_unescaped(tmp_path):
    _write_library_file(tmp_path, r'"0" "D:\\Steam Library"')
    assert steam_libraries([tmp_path]) == [tmp_path, Path(r"D:\Steam Library")]


def test_tilde_is_expanded_in_roots_and_vdf_entries(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "steam"
    _write_library_file(root, '"path" "~/extra library"')
    assert steam_libraries(["~/steam"]) == [root, tmp_path / "extra library"]


def test_game_dir_override_takes_precedence_even_when_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    suffix = "steamapps/common/Game"
    (tmp_path / suffix).mkdir(parents=True)
    assert discover_steam_game_dir([tmp_path], suffix, override="~/missing") == tmp_path / "missing"


def test_game_dir_is_first_matching_directory_across_libraries(tmp_path):
    root = tmp_path / "steam"
    first = tmp_path / "first library"
    second = tmp_path / "second library"
    suffix = Path("steamapps/common/Game")
    _write_library_file(root, f'"0" "{first}"\n"1" "{second}"')
    (root / suffix).parent.mkdir()
    (root / suffix).touch()
    (first / suffix).mkdir(parents=True)
    (second / suffix).mkdir(parents=True)
    assert discover_steam_game_dir([root], suffix) == first / suffix


def test_game_dir_returns_none_when_missing(tmp_path):
    assert discover_steam_game_dir([tmp_path], "steamapps/common/Game", override="") is None
