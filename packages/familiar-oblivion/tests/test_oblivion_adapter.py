"""Tests for the Oblivion Remastered adapter."""

import asyncio
import time

import pytest
from familiar.interfaces import ConfigError
from familiar_oblivion.adapter import OblivionAdapter
from familiar_oblivion.telemetry import Book, parse_snapshot

SNAPSHOT = """\
FORMAT|1
SESSION|abc123
STATE|connected
PLAYER|80|100|20|40|50|100|12|500|1|0|0|14.5|3|2|75|1|0|0|0|0
MENUS|0|
CELL|LOC_FN_ImperialDungeon01
WORLD|Tamriel
REGION|Heartlands
POS|1|2|3
ATTRIBUTES|31|32|33|34|35|36|37|38
SKILLS|1|2|3|4|5|6|7|8|9|10|11|12|13|14|15|16|17|18|19|20|21
STATS|5|1|2|0
END
"""


@pytest.fixture
def adapter(tmp_path):
    telemetry = tmp_path / "state.txt"
    telemetry.write_text(SNAPSHOT)
    ad = OblivionAdapter({"telemetry_file": str(telemetry)})
    ad.reader.poll_snapshot()
    return ad


def test_identity_and_capabilities(adapter):
    assert (adapter.game, adapter.name) == ("oblivion", "oblivion")
    assert adapter.display_name == "Oblivion Remastered"
    assert adapter.capabilities == {"events", "snapshot"}
    assert set(adapter.watchables()) == {"health", "magicka", "fatigue"}
    assert adapter.tools() == []


def test_invalid_poll_interval_rejected(tmp_path):
    with pytest.raises(ConfigError):
        OblivionAdapter({"poll_interval_s": 0, "telemetry_file": str(tmp_path / "x")})


def test_disconnected_adapter(tmp_path):
    ad = OblivionAdapter({"telemetry_file": str(tmp_path / "missing.txt")})
    ad.reader.poll_snapshot()
    assert ad.describe() == ""
    assert ad.whereabouts() is None
    assert ad.scene_context().frame == ""
    snap = asyncio.run(ad.snapshot())
    assert snap["connected"] is False and snap["paused"] is True
    assert asyncio.run(ad.perform("character_build", {}))["status"] == "unavailable"


def test_snapshot_whereabouts_and_describe(adapter):
    snap = asyncio.run(adapter.snapshot())
    assert snap["connected"] and snap["driving"] and not snap["paused"]
    assert snap["cell"] == "Imperial Dungeon 01"
    assert snap["fatigue_pct"] == 50
    assert snap["ready_to_level"] is True and snap["bounty"] == 75
    where = adapter.whereabouts()
    assert where["place"] == "Imperial Dungeon 01"
    assert where["region"] == "Heartlands"
    assert where["activity"] == "fighting"
    text = adapter.describe()
    assert "Imperial Dungeon 01" in text and "Level 12" in text
    assert "Ready to level up" in text and "Bounty of 75" in text
    assert "Gold 500" in text
    assert adapter.scene_context().frame == text


def test_paused_when_menu_mode_is_not_gameplay(adapter):
    adapter.reader.state.menu_mode = 1
    snap_inv = asyncio.run(adapter.snapshot())
    assert not snap_inv["paused"] and snap_inv["driving"]

    adapter.reader.state.menu_mode = 2
    snap = asyncio.run(adapter.snapshot())
    assert snap["paused"] and not snap["driving"]
    assert adapter.watch_sample().valid is False


def test_book_menu_allows_speech_and_describes_book(adapter):
    state = adapter.reader.state
    state.menu_mode = 2
    state.menus = ("BookMenu",)
    state.book = Book("123", "LOC_FN_AlembicManual", "skill:alchemy", True, "")

    assert not asyncio.run(adapter.snapshot())["paused"]
    assert "Reading: 'Alembic Manual'." in adapter.scene_context().frame

    state.menus = ("BookMenu", "PauseMenu")
    assert asyncio.run(adapter.snapshot())["paused"]


def test_whereabouts_falls_back_to_region_in_wilderness(adapter):
    adapter.reader.state.cell = ""
    where = adapter.whereabouts()
    assert where is not None
    assert where["place"] == "Heartlands"
    assert where["region"] == "Heartlands"


def test_watch_sample(adapter):
    sample = adapter.watch_sample()
    assert sample.values == {"health": 80.0, "magicka": 50.0, "fatigue": 50.0}
    assert sample.valid


def test_character_build(adapter):
    assert adapter.actions()["character_build"].read_only
    result = asyncio.run(adapter.perform("character_build", {}))
    assert result["status"] == "done"
    assert len(result["skills"]) == 21
    assert result["skills"]["Blade"] == 3
    assert result["skill_details"]["Blade"] == {"attribute": "Strength", "specialization": "Combat"}
    assert result["attributes"]["luck"] == 38
    assert result["gold"] == 500
    assert (result["fame"], result["infamy"], result["bounty"]) == (3, 2, 75)
    assert result["ready_to_level"] is True
    assert asyncio.run(adapter.perform("nope", {}))["status"] == "unknown"


def test_events_poll_emits_and_closes(adapter):
    state = parse_snapshot(SNAPSHOT)
    assert state is not None
    adapter.reader.state.mtime = time.time()
    adapter._poll()
    assert adapter._acquired_monotonic > 0

    async def run():
        adapter.interval_s = 0.01
        agen = adapter.events()
        task = asyncio.create_task(anext(agen))
        await asyncio.sleep(0.05)
        await adapter.aclose()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    assert adapter.closed
