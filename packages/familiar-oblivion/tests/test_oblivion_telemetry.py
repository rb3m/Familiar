import pytest
from familiar.interfaces import load_data
from familiar_oblivion.telemetry import Book, PersuasionEvent, TelemetryReader, parse_snapshot

SNAPSHOT = """\
FORMAT|1
SESSION|a1b2c3d4
STATE|connected
PLAYER|80.5|100|10|20|180|150|24|1234|1|0|1|14.5|12|7|50|1|0|1|0|1
MENUS|2|InventoryMenu;MapMenu
CELL|Market District
WORLD|Tamriel
REGION|Heartlands
POS|1234.5|-44.9|100.0
ATTRIBUTES|31|32|33|34|35|36|37|38
SKILLS|50.5|51|52|53|54|55|56|57|58|59|60|61|62|63|64|65|66|67|68|69|70
STATS|76|4|22|1
END
"""

DISCONNECTED = "FORMAT|1\nSESSION|a1b2c3d4\nSTATE|disconnected\nEND\n"


def test_connected_snapshot():
    state = parse_snapshot(SNAPSHOT)
    assert state is not None
    assert state.connected
    assert state.session_id == "a1b2c3d4"
    assert state.format_version == 1
    assert (state.hp, state.max_hp, state.hp_pct) == (80.5, 100, 80.5)
    assert (state.magicka, state.max_magicka, state.magicka_pct) == (10, 20, 50)
    assert (state.fatigue, state.max_fatigue, state.fatigue_pct) == (180, 150, 100)
    assert (state.level, state.gold, state.game_hour) == (24, 1234, 14.5)
    assert (state.fame, state.infamy, state.bounty) == (12, 7, 50)
    assert state.in_combat and state.in_interior and state.ready_to_level
    assert not state.sneaking and not state.in_se_world and not state.riding_horse
    assert state.over_encumbered and state.sleeping
    assert state.menu_mode == 2
    assert state.menus == ("InventoryMenu", "MapMenu")
    assert (state.cell, state.worldspace, state.region) == (
        "Market District",
        "Tamriel",
        "Heartlands",
    )
    assert state.position == (1234.5, -44.9, 100)
    assert state.attributes == dict(
        zip(
            [
                "strength",
                "intelligence",
                "willpower",
                "agility",
                "speed",
                "endurance",
                "personality",
                "luck",
            ],
            range(31, 39),
            strict=True,
        )
    )
    assert state.skills == dict(
        zip(
            [
                "armorer",
                "athletics",
                "blade",
                "block",
                "blunt",
                "hand_to_hand",
                "heavy_armor",
                "alchemy",
                "alteration",
                "conjuration",
                "destruction",
                "illusion",
                "mysticism",
                "restoration",
                "acrobatics",
                "light_armor",
                "marksman",
                "mercantile",
                "security",
                "sneak",
                "speechcraft",
            ],
            [50.5, *range(51, 71)],
            strict=True,
        )
    )
    assert (
        state.days_passed,
        state.oblivion_gates_shut,
        state.quests_completed,
        state.murders,
    ) == (76, 4, 22, 1)


@pytest.mark.parametrize("tag", ["FORMAT", "STATE", "PLAYER", "END"])
def test_missing_required_record(tag):
    text = "\n".join(line for line in SNAPSHOT.splitlines() if line.split("|")[0] != tag)
    assert parse_snapshot(text) is None


@pytest.mark.parametrize("version", ["2", "1.5", ""])
def test_wrong_format_version(version):
    assert parse_snapshot(SNAPSHOT.replace("FORMAT|1", f"FORMAT|{version}")) is None


def test_ignores_future_tags_and_parses_empty_menus():
    text = SNAPSHOT.replace("MENUS|2|InventoryMenu;MapMenu", "MENUS|0|").replace(
        "END", "BOOK|example\nBOOKTEXT|a|b\nFOLLOWER|example\nQUEST|example\nEND"
    )
    state = parse_snapshot(text)
    assert state is not None and state.connected
    assert state.menu_mode == 0
    assert state.menus == ()
    assert state.book is None
    assert state.persuasion is None


def test_book_and_text_records():
    text = SNAPSHOT.replace(
        "END",
        "BOOK|000123AB|A Dance in Fire|skill:mercantile|1\n"
        "BOOKTEXT|<font face='1'>Opening</font>  [pagebreak]  Words | more\nEND",
    )
    state = parse_snapshot(text)
    assert state is not None
    assert state.book == Book(
        "000123AB", "A Dance in Fire", "skill:mercantile", True, "Opening Words | more"
    )


def test_booktext_before_book_is_ignored():
    text = SNAPSHOT.replace("END", "BOOKTEXT|Stray text\nBOOK|123|A Note||0\nEND")
    state = parse_snapshot(text)
    assert state is not None
    assert state.book == Book("123", "A Note", "", False, "")


@pytest.mark.parametrize(("delta", "active"), [(8.5, True), (-12.0, False)])
def test_persuasion_record(delta, active):
    text = SNAPSHOT.replace("END", f"PERSUASION|7|Agnete|{delta}|74|{int(active)}\nEND")
    state = parse_snapshot(text)
    assert state is not None
    assert state.persuasion == PersuasionEvent(7, "Agnete", delta, 74, active)


def test_reader_preserves_valid_state_through_partial_write(tmp_path):
    file = tmp_path / "telemetry.txt"
    reader = TelemetryReader(file)
    assert not reader.poll_snapshot().connected
    assert not reader.last_valid

    file.write_text(SNAPSHOT, encoding="utf-8")
    first = reader.poll_snapshot()
    assert reader.last_valid
    assert reader.fresh(now=first.mtime + 12)
    assert not reader.fresh(now=first.mtime + 12.1)

    file.write_text(SNAPSHOT.replace("PLAYER|80.5|100", "PLAYER|80.5"), encoding="utf-8")
    assert reader.poll_snapshot() is first
    assert not reader.last_valid

    file.write_text(DISCONNECTED, encoding="utf-8")
    state = reader.poll_snapshot()
    assert reader.last_valid
    assert not state.connected
    assert not reader.fresh()
    assert state.session_id == first.session_id
    assert state.hp_pct == state.magicka_pct == state.fatigue_pct == 0


def test_skill_catalog_covers_snapshot_keys():
    rules = load_data("familiar_oblivion", "rules").value
    skills = load_data("familiar_oblivion", "skills").value["skills"]
    assert list(skills) == rules["skill_keys"]
    for specialization in ("Combat", "Magic", "Stealth"):
        assert sum(skill["specialization"] == specialization for skill in skills.values()) == 7
    assert {skill["attribute"].lower() for skill in skills.values()} <= set(rules["attribute_keys"])
