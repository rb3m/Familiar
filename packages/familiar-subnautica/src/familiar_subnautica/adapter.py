"""Subnautica GameAdapter, Watchable, SceneContext and read-only tools."""

import asyncio
import math
import time
from collections import deque

from familiar.interfaces import (
    PLUGIN_API_VERSION,
    ActionSpec,
    ConfigError,
    SceneContext,
    ToolSpec,
    WatchSample,
    WatchSpec,
    load_data,
    spoken,
)

from .events import EventDetector, _biome_key
from .paths import find_paths
from .telemetry import SubnauticaState, TelemetryReader

_STATUS_DESCRIPTION = (
    "Read the captain's current vitals, depth, biome and vehicle status in Subnautica."
)
_NO_PARAMETERS = {"type": "object", "properties": {}, "additionalProperties": False}


class SubnauticaAdapter:
    """Familiar GameAdapter for Subnautica via the BepInEx telemetry plugin."""

    game = "subnautica"
    name = "subnautica"
    display_name = "Subnautica"
    icon = "🌊"
    api_version = PLUGIN_API_VERSION
    capabilities = frozenset({"events", "snapshot"})

    def __init__(self, settings: dict) -> None:
        rules = load_data("familiar_subnautica", "rules").value
        self.interval_s = float(settings.get("poll_interval_s", rules["poll_interval_s"]))
        if not math.isfinite(self.interval_s) or self.interval_s <= 0:
            raise ConfigError("poll_interval_s must be positive and finite")
        self.settings = dict(settings)
        self.paths = find_paths(settings)
        stale_after_s = float(settings.get("stale_after_s", rules["stale_after_s"]))
        self.reader = TelemetryReader(self.paths.telemetry_file, stale_after_s=stale_after_s)
        self.detector = EventDetector()
        self._biomes = load_data("familiar_subnautica", "biomes").value.get("biomes", {})
        self._acquired_monotonic = 0.0
        self.closed = False

    def _poll(self):
        state = self.reader.poll_snapshot()
        if not self.reader.fresh():
            self.detector.reset()
            return []
        self._acquired_monotonic = time.monotonic()
        return self.detector.update(state, self.reader.new_events)

    async def events(self):
        pending = deque()
        try:
            while not self.closed:
                if pending:
                    yield pending.popleft()
                    continue
                pending.extend(await asyncio.to_thread(self._poll))
                await asyncio.sleep(self.interval_s)
        finally:
            await self.aclose()

    def _connected(self) -> bool:
        return self.reader.fresh()

    def _paused(self) -> bool:
        if not self._connected():
            return True
        quiet = self.reader.state.quiet
        # pda_open deliberately does not silence banter (like Skyrim's banter_menus).
        return quiet.paused or quiet.subtitles_queued or quiet.voice_playing

    def _biome_name(self, state: SubnauticaState) -> str:
        info = self._biomes.get(_biome_key(state.biome), {})
        return str(info.get("name", state.biome))

    async def snapshot(self) -> dict:
        state = self.reader.state
        connected = self._connected()
        paused = self._paused()
        vehicle = state.vehicle
        return {
            "connected": connected,
            "paused": paused,
            "driving": connected and not paused,
            "game_mode": state.game_mode,
            "biome": state.biome,
            "depth_m": state.depth_m,
            "hp_pct": round(state.hp_pct),
            "o2_s": state.o2,
            "food": state.food,
            "water": state.water,
            "underwater": state.underwater,
            "inside_base": state.base.inside,
            "vehicle": vehicle.kind if vehicle else None,
            "day": state.day,
        }

    def whereabouts(self) -> dict | None:
        if not self._connected():
            return None
        state = self.reader.state
        if not state.biome:
            return None
        if state.vehicle is not None:
            activity = f"piloting the {state.vehicle.kind}"
        elif state.base.inside:
            activity = "indoors"
        elif state.underwater:
            activity = "swimming"
        else:
            activity = "on the surface"
        return {
            "place_key": f"subnautica:{_biome_key(state.biome)}",
            "place": self._biome_name(state),
            "region": "Planet 4546B",
            "activity": activity,
        }

    def describe(self) -> str:
        if not self._connected():
            return ""
        state = self.reader.state
        lines = [
            f"Subnautica — {self._biome_name(state) or 'unknown waters'}",
            (
                f"Day {state.day}, depth {spoken(state.depth_m, 'm')}. "
                f"Mode: {state.game_mode or 'unknown'}."
            ),
            (
                f"Captain: health {spoken(state.hp_pct, '%')}, "
                f"oxygen {spoken(state.o2, 's')}, "
                f"food {state.food:.0f}, water {state.water:.0f}."
            ),
        ]
        lines.extend(self._vehicle_lines(state))
        return "\n".join(lines)

    def _vehicle_lines(self, state: SubnauticaState) -> list[str]:
        lines = []
        vehicle = state.vehicle
        if vehicle is not None:
            lines.append(
                f"Piloting the {vehicle.kind} '{vehicle.name}': "
                f"hull {spoken(vehicle.hp_pct, '%')}, "
                f"power {spoken(vehicle.power_pct, '%')}, "
                f"crush depth {spoken(vehicle.crush_depth_m, 'm')}."
            )
        cyclops = state.cyclops
        if cyclops is not None:
            lines.append(
                f"Cyclops: {cyclops.fires} fires, {cyclops.leaks} leaks, "
                f"engine {'on' if cyclops.engine_on else 'off'}."
            )
        if state.base.inside:
            lines.append("Status: Inside a base or the Cyclops.")
        return lines

    def scene_context(self) -> SceneContext:
        if not self._connected():
            return SceneContext(frame="", topics=())
        return SceneContext(frame=self.describe(), topics=())

    def watchables(self) -> dict[str, WatchSpec]:
        return {
            "depth": WatchSpec("m", "Depth below the surface"),
            "oxygen": WatchSpec("s", "Seconds of breath remaining"),
            "crush_margin": WatchSpec("m", "Metres left before the vehicle's crush depth"),
            "vehicle_power": WatchSpec("%", "Current vehicle power percentage"),
            "food": WatchSpec("count", "Food level"),
            "water": WatchSpec("count", "Water level"),
            "hp": WatchSpec("%", "Captain health percentage"),
        }

    def watch_sample(self) -> WatchSample:
        state = self.reader.state
        connected = self._connected()
        crush_margin = self._watch_crush_margin(state)
        vehicle_power = self._watch_vehicle_power(state)
        values = {
            "depth": state.depth_m,
            "oxygen": state.o2 if state.max_o2 > 0 else None,
            "crush_margin": crush_margin,
            "vehicle_power": vehicle_power,
            "food": state.food,
            "water": state.water,
            "hp": state.hp_pct if state.max_hp > 0 else None,
        }
        return WatchSample(
            values=values if connected else dict.fromkeys(values),
            context=_biome_key(state.biome) or "subnautica",
            valid=connected and not self._paused(),
            predictable=False,
            timestamp=self._acquired_monotonic if connected else 0.0,
        )

    @staticmethod
    def _watch_crush_margin(state: SubnauticaState) -> float | None:
        if state.vehicle is not None and state.vehicle.crush_depth_m > 0:
            return state.vehicle.crush_depth_m - state.vehicle.depth_m
        if state.cyclops is not None and state.cyclops.crush_depth_m > 0:
            return state.cyclops.crush_depth_m - state.depth_m
        return None

    @staticmethod
    def _watch_vehicle_power(state: SubnauticaState) -> float | None:
        if state.vehicle is not None and state.vehicle.max_power > 0:
            return state.vehicle.power_pct
        if state.base.is_cyclops and state.base.max_power > 0:
            return 100.0 * state.base.power / state.base.max_power
        return None

    def actions(self) -> dict[str, ActionSpec]:
        return {
            "subnautica_status": ActionSpec(
                description=_STATUS_DESCRIPTION, parameters=_NO_PARAMETERS, read_only=True
            ),
        }

    async def perform(self, name: str, arguments: dict) -> dict:
        if not self._connected():
            return {"status": "unavailable", "detail": "Subnautica is not connected."}
        if name == "subnautica_status":
            return self._status(self.reader.state)
        return {"status": "unknown", "detail": f"Unknown Subnautica query: {name}"}

    def _status(self, state: SubnauticaState) -> dict:
        return {
            "status": "done",
            "detail": self.describe(),
            "biome": self._biome_name(state),
            "depth": spoken(state.depth_m, "m"),
            "oxygen": spoken(state.o2, "s"),
            "health": spoken(state.hp_pct, "%"),
            "food": round(state.food),
            "water": round(state.water),
            "vehicle": state.vehicle.kind if state.vehicle else None,
        }

    def tools(self) -> list[ToolSpec]:
        return [ToolSpec("subnautica_status", _STATUS_DESCRIPTION, _NO_PARAMETERS)]

    async def aclose(self) -> None:
        self.closed = True
