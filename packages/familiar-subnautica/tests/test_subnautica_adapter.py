"""Tests for the Subnautica adapter."""

import asyncio
import time

import pytest
from familiar.interfaces import Watchable
from familiar_subnautica.adapter import SubnauticaAdapter

SNAPSHOT = """\
FORMAT|1
SESSION|abc|2026-12-15T10:00Z|Survival
PLAYER|80|100|30|45|55|60|120.4|kelp_Forest|1|Dive|0|0|18|7|0.4
EQUIP|Fins|None|None|None|None
VEHICLE|seamoth|Moth|90|100|50|100|120.4|200|0
QUIET|0|0|0|0
END
"""


@pytest.fixture
def adapter(tmp_path):
    telemetry = tmp_path / "telemetry.txt"
    telemetry.write_text(SNAPSHOT, encoding="utf-8")
    instance = SubnauticaAdapter({"telemetry_file": str(telemetry), "game_dir": str(tmp_path)})
    instance.reader.poll_snapshot()
    return instance, telemetry


def test_metadata_and_protocols(adapter):
    instance, _ = adapter
    assert instance.game == instance.name == "subnautica"
    assert instance.display_name == "Subnautica"
    assert instance.capabilities == frozenset({"events", "snapshot"})
    assert isinstance(instance, Watchable)


def test_invalid_poll_interval_rejected(tmp_path):
    from familiar.interfaces import ConfigError

    with pytest.raises(ConfigError):
        SubnauticaAdapter({"poll_interval_s": 0, "game_dir": str(tmp_path)})


def test_entry_point_registered():
    from importlib.metadata import entry_points

    found = {ep.name: ep.value for ep in entry_points(group="familiar.games")}
    assert found["subnautica"] == "familiar_subnautica.adapter:SubnauticaAdapter"


def test_disconnected_adapter_is_paused_and_empty(tmp_path):
    instance = SubnauticaAdapter({"game_dir": str(tmp_path)})
    assert instance._paused() is True
    assert instance.whereabouts() is None
    assert instance.describe() == ""
    assert instance.scene_context().frame == ""
    sample = instance.watch_sample()
    assert sample.valid is False
    assert set(sample.values.values()) == {None}


def test_paused_follows_quiet_flags_but_not_pda(adapter):
    instance, telemetry = adapter
    assert instance._paused() is False
    for quiet, expected in (
        ("0|1|0|0", False),  # pda_open only
        ("1|0|0|0", True),
        ("0|0|1|0", True),
        ("0|0|0|1", True),
    ):
        telemetry.write_text(SNAPSHOT.replace("QUIET|0|0|0|0", f"QUIET|{quiet}"))
        instance.reader.poll_snapshot()
        assert instance._paused() is expected, quiet


def test_whereabouts(adapter):
    instance, _ = adapter
    place = instance.whereabouts()
    assert place == {
        "place_key": "subnautica:kelp",
        "place": "Kelp Forest",
        "region": "Planet 4546B",
        "activity": "piloting the seamoth",
    }


def test_whereabouts_activities(adapter):
    instance, telemetry = adapter
    swim = SNAPSHOT.replace("VEHICLE|seamoth|Moth|90|100|50|100|120.4|200|0", "VEHICLE|none")
    telemetry.write_text(swim)
    instance.reader.poll_snapshot()
    assert instance.whereabouts()["activity"] == "swimming"
    telemetry.write_text(swim.replace("|1|Dive|", "|0|Walk|"))
    instance.reader.poll_snapshot()
    assert instance.whereabouts()["activity"] == "on the surface"


def test_describe_uses_si_units(adapter):
    instance, _ = adapter
    text = instance.describe()
    assert "Kelp Forest" in text
    assert "120 metres" in text
    assert "30 seconds" in text
    assert "seamoth 'Moth'" in text
    assert "feet" not in text


def test_scene_context_frame_matches_describe(adapter):
    instance, _ = adapter
    assert instance.scene_context().frame == instance.describe()


def test_snapshot(adapter):
    instance, _ = adapter
    snap = asyncio.run(instance.snapshot())
    assert snap["connected"] is True
    assert snap["driving"] is True
    assert snap["vehicle"] == "seamoth"
    assert snap["hp_pct"] == 80


def test_watchables_and_sample(adapter):
    instance, _ = adapter
    specs = instance.watchables()
    assert set(specs) == {
        "depth",
        "oxygen",
        "crush_margin",
        "vehicle_power",
        "food",
        "water",
        "hp",
    }
    instance._acquired_monotonic = time.monotonic()
    sample = instance.watch_sample()
    assert sample.valid is True
    assert sample.values["depth"] == pytest.approx(120.4)
    assert sample.values["oxygen"] == 30
    assert sample.values["crush_margin"] == pytest.approx(79.6)
    assert sample.values["vehicle_power"] == 50
    assert sample.values["hp"] == 80
    assert sample.context == "kelp"


def test_watch_sample_without_vehicle_has_no_vehicle_values(adapter):
    instance, telemetry = adapter
    telemetry.write_text(
        SNAPSHOT.replace("VEHICLE|seamoth|Moth|90|100|50|100|120.4|200|0", "VEHICLE|none")
    )
    instance.reader.poll_snapshot()
    sample = instance.watch_sample()
    assert sample.values["crush_margin"] is None
    assert sample.values["vehicle_power"] is None


def test_subnautica_status_tool(adapter):
    instance, _ = adapter
    assert [tool.name for tool in instance.tools()] == ["subnautica_status"]
    assert instance.actions()["subnautica_status"].read_only is True
    result = asyncio.run(instance.perform("subnautica_status", {}))
    assert result["status"] == "done"
    assert result["depth"] == "120 metres"
    assert result["oxygen"] == "30 seconds"
    assert result["health"] == "80 percent"
    assert result["vehicle"] == "seamoth"


def test_status_tool_unavailable_and_unknown(adapter, tmp_path):
    instance, _ = adapter
    assert asyncio.run(instance.perform("nope", {}))["status"] == "unknown"
    offline = SubnauticaAdapter({"game_dir": str(tmp_path)})
    assert asyncio.run(offline.perform("subnautica_status", {}))["status"] == "unavailable"


def test_poll_feeds_detector_with_new_plugin_events(adapter):
    instance, telemetry = adapter
    assert instance._poll() == []  # seeds
    # time.time() mtime so the reader sees it as fresh.
    body = SNAPSHOT.replace("END", "EVENT|1|t|damage|seamoth|ReaperLeviathan|Normal|30|1\nEND")
    telemetry.write_text(body)
    events = instance._poll()
    assert [event.kind for event in events] == ["leviathan_attack"]


def test_events_stream_closes(adapter):
    instance, _ = adapter

    async def run():
        await instance.aclose()
        return [event async for event in instance.events()]

    assert asyncio.run(run()) == []
