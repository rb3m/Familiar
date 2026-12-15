"""Skyrim Special Edition GameAdapter, Watchable, SceneContext and read-only tools."""

import asyncio
import math
import time
from collections import deque

from familiar.interfaces import (
    PLUGIN_API_VERSION,
    ActionSpec,
    ConfigError,
    SceneContext,
    WatchSample,
    WatchSpec,
    load_data,
)

from .events import EventDetector
from .paths import find_paths
from .telemetry import SkyrimState, TelemetryReader


def _time_of_day(hour: float) -> str:
    if 5.0 <= hour < 12.0:
        return "morning"
    if 12.0 <= hour < 17.0:
        return "afternoon"
    if 17.0 <= hour < 21.0:
        return "evening"
    return "night"


class SkyrimAdapter:
    """Familiar GameAdapter for Skyrim Special Edition via the SKSE telemetry plugin."""

    game = "skyrim"
    name = "skyrim"
    display_name = "Skyrim Special Edition"
    icon = "🐉"
    api_version = PLUGIN_API_VERSION
    capabilities = frozenset({"events", "snapshot"})

    def __init__(self, settings: dict) -> None:
        rules = load_data("familiar_skyrim", "rules").value
        self.interval_s = float(settings.get("poll_interval_s", rules["poll_interval_s"]))
        if not math.isfinite(self.interval_s) or self.interval_s <= 0:
            raise ConfigError("poll_interval_s must be positive and finite")
        self.settings = dict(settings)
        self.paths = find_paths(settings)
        stale_after_s = float(settings.get("stale_after_s", rules["stale_after_s"]))
        self.reader = TelemetryReader(self.paths.telemetry_file, stale_after_s=stale_after_s)
        self.detector = EventDetector()
        self._skills = load_data("familiar_skyrim", "skills").value.get("skills", {})
        self._acquired_monotonic = 0.0
        self.closed = False

    def _poll(self):
        state = self.reader.poll_snapshot()
        if not self.reader.fresh():
            self.detector.reset()
            return []
        self._acquired_monotonic = time.monotonic()
        return self.detector.update(state)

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
        return self.detector.is_silent_menu(self.reader.state.menus)

    async def snapshot(self) -> dict:
        state = self.reader.state
        connected = self._connected()
        paused = self._paused()
        return {
            "connected": connected,
            "paused": paused,
            "driving": connected and not paused,
            "cell": state.cell,
            "worldspace": state.worldspace,
            "location": state.location,
            "level": state.level,
            "gold": state.gold,
            "hp_pct": round(state.hp_pct),
            "magicka_pct": round(state.magicka_pct),
            "stamina_pct": round(state.stamina_pct),
            "dragon_souls": state.dragon_souls,
            "in_combat": state.in_combat,
            "sneaking": state.sneaking,
            "in_interior": state.in_interior,
            "game_hour": state.game_hour,
        }

    def whereabouts(self) -> dict | None:
        if not self._connected():
            return None
        state = self.reader.state
        place = state.location or state.cell
        if not place:
            return None
        region = state.worldspace or "Skyrim"
        if state.in_combat:
            activity = "fighting"
        elif state.sneaking:
            activity = "sneaking"
        else:
            activity = "exploring"
        return {
            "place_key": f"{region.lower()}:{place.lower()}",
            "place": place,
            "region": region,
            "activity": activity,
        }

    def describe(self) -> str:
        if not self._connected():
            return ""
        state = self.reader.state
        place = state.location or state.cell or state.worldspace or "Skyrim"
        tod = _time_of_day(state.game_hour)
        lines = [
            f"Skyrim Special Edition — {place}",
            f"Local time: {tod} ({state.game_hour:04.1f}h).",
            (
                f"Dragonborn: Level {state.level}, "
                f"HP {state.hp:.0f}/{state.max_hp:.0f} ({state.hp_pct:.0f}%), "
                f"Magicka {state.magicka:.0f}/{state.max_magicka:.0f} ({state.magicka_pct:.0f}%), "
                f"Stamina {state.stamina:.0f}/{state.max_stamina:.0f} ({state.stamina_pct:.0f}%), "
                f"Gold {state.gold}, Dragon souls {state.dragon_souls}."
            ),
        ]
        if state.in_combat:
            lines.append("Status: Currently in combat.")
        if state.sneaking:
            lines.append("Status: Sneaking.")
        if state.book is not None:
            lines.append(f"Reading: '{state.book.title}'.")
        return "\n".join(lines)

    def scene_context(self) -> SceneContext:
        if not self._connected():
            return SceneContext(frame="", topics=())
        return SceneContext(frame=self.describe(), topics=())

    def watchables(self) -> dict[str, WatchSpec]:
        return {
            "health": WatchSpec("%", "Dragonborn health percentage"),
            "magicka": WatchSpec("%", "Dragonborn magicka percentage"),
            "stamina": WatchSpec("%", "Dragonborn stamina percentage"),
        }

    def watch_sample(self) -> WatchSample:
        state = self.reader.state
        connected = self._connected()
        return WatchSample(
            values={
                "health": state.hp_pct if connected and state.max_hp > 0 else None,
                "magicka": state.magicka_pct if connected and state.max_magicka > 0 else None,
                "stamina": state.stamina_pct if connected and state.max_stamina > 0 else None,
            },
            context=state.worldspace or "skyrim",
            valid=connected and not self._paused(),
            predictable=False,
            timestamp=self._acquired_monotonic if connected else 0.0,
        )

    def actions(self) -> dict[str, ActionSpec]:
        return {
            "character_build": ActionSpec(
                description=(
                    "Inspect the Dragonborn's level and all 18 skills to give grounded "
                    "advice on which skills to raise next."
                ),
                parameters={"type": "object", "properties": {}, "additionalProperties": False},
                read_only=True,
            ),
        }

    async def perform(self, name: str, arguments: dict) -> dict:
        if not self._connected():
            return {"status": "unavailable", "detail": "Skyrim Special Edition is not connected."}
        state = self.reader.state
        if name == "character_build":
            return self._character_build(state)
        return {"status": "unknown", "detail": f"Unknown Skyrim query: {name}"}

    def _character_build(self, state: SkyrimState) -> dict:
        skills_out: dict[str, float] = {}
        details: dict[str, dict] = {}
        for key, value in state.skills.items():
            info = self._skills.get(key, {})
            label = str(info.get("label", key))
            skills_out[label] = value
            details[label] = {
                "attribute": info.get("attribute", ""),
                "role": info.get("role", ""),
            }
        return {
            "status": "done",
            "detail": f"Level {state.level} build retrieved.",
            "level": state.level,
            "skills": skills_out,
            "skill_details": details,
        }

    def tools(self) -> list:
        return []

    async def aclose(self) -> None:
        self.closed = True
