"""Oblivion Remastered GameAdapter, Watchable, SceneContext and read-only tools."""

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

from .events import EventDetector, format_place_name
from .paths import find_paths
from .telemetry import OblivionState, TelemetryReader


def _time_of_day(hour: float) -> str:
    if 5.0 <= hour < 12.0:
        return "morning"
    if 12.0 <= hour < 17.0:
        return "afternoon"
    if 17.0 <= hour < 21.0:
        return "evening"
    return "night"


class OblivionAdapter:
    """Familiar GameAdapter for Oblivion Remastered via the OBSE64 telemetry plugin."""

    game = "oblivion"
    name = "oblivion"
    display_name = "Oblivion Remastered"
    icon = "🛡️"
    api_version = PLUGIN_API_VERSION
    capabilities = frozenset({"events", "snapshot"})

    def __init__(self, settings: dict) -> None:
        rules = load_data("familiar_oblivion", "rules").value
        self.interval_s = float(settings.get("poll_interval_s", rules["poll_interval_s"]))
        if not math.isfinite(self.interval_s) or self.interval_s <= 0:
            raise ConfigError("poll_interval_s must be positive and finite")
        self.settings = dict(settings)
        self.paths = find_paths(settings)
        stale_after_s = float(settings.get("stale_after_s", rules["stale_after_s"]))
        self.reader = TelemetryReader(self.paths.telemetry_file, stale_after_s=stale_after_s)
        self.detector = EventDetector()
        self._skills = load_data("familiar_oblivion", "skills").value.get("skills", {})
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
        return self.detector.is_silent(self.reader.state)

    def _place(self, state: OblivionState) -> str:
        return self.detector.place_name(state)

    async def snapshot(self) -> dict:
        state = self.reader.state
        connected = self._connected()
        paused = self._paused()
        return {
            "connected": connected,
            "paused": paused,
            "driving": connected and not paused,
            "cell": self._place(state),
            "worldspace": state.worldspace,
            "region": state.region,
            "level": state.level,
            "gold": state.gold,
            "hp_pct": round(state.hp_pct),
            "magicka_pct": round(state.magicka_pct),
            "fatigue_pct": round(state.fatigue_pct),
            "in_combat": state.in_combat,
            "sneaking": state.sneaking,
            "in_interior": state.in_interior,
            "in_se_world": state.in_se_world,
            "ready_to_level": state.ready_to_level,
            "bounty": state.bounty,
            "game_hour": state.game_hour,
        }

    def whereabouts(self) -> dict | None:
        if not self._connected():
            return None
        state = self.reader.state
        place = self._place(state)
        if not place:
            return None
        region = state.region or state.worldspace or "Cyrodiil"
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
        place = self._place(state) or state.region or state.worldspace or "Cyrodiil"
        tod = _time_of_day(state.game_hour)
        lines = [
            f"Oblivion Remastered — {place}",
            f"Local time: {tod} ({state.game_hour:04.1f}h).",
            (
                f"Hero: Level {state.level}, "
                f"HP {state.hp:.0f}/{state.max_hp:.0f} ({state.hp_pct:.0f}%), "
                f"Magicka {state.magicka:.0f}/{state.max_magicka:.0f} ({state.magicka_pct:.0f}%), "
                f"Fatigue {state.fatigue:.0f}/{state.max_fatigue:.0f} "
                f"({state.fatigue_pct:.0f}%), Gold {state.gold}."
            ),
        ]
        statuses = [
            (state.in_combat, "Status: Currently in combat."),
            (state.sneaking, "Status: Sneaking."),
            (state.in_se_world, "Status: In the Shivering Isles."),
            (state.ready_to_level, "Status: Ready to level up; needs sleep in a bed."),
            (state.bounty > 0, f"Status: Bounty of {state.bounty} gold."),
        ]
        lines.extend(text for active, text in statuses if active)
        if state.book is not None:
            lines.append(f"Reading: '{format_place_name(state.book.title)}'.")
        return "\n".join(lines)

    def scene_context(self) -> SceneContext:
        if not self._connected():
            return SceneContext(frame="", topics=())
        return SceneContext(frame=self.describe(), topics=())

    def watchables(self) -> dict[str, WatchSpec]:
        return {
            "health": WatchSpec("%", "Hero health percentage"),
            "magicka": WatchSpec("%", "Hero magicka percentage"),
            "fatigue": WatchSpec("%", "Hero fatigue percentage"),
        }

    def watch_sample(self) -> WatchSample:
        state = self.reader.state
        connected = self._connected()
        return WatchSample(
            values={
                "health": state.hp_pct if connected and state.max_hp > 0 else None,
                "magicka": state.magicka_pct if connected and state.max_magicka > 0 else None,
                "fatigue": state.fatigue_pct if connected and state.max_fatigue > 0 else None,
            },
            context=state.worldspace or "oblivion",
            valid=connected and not self._paused(),
            predictable=False,
            timestamp=self._acquired_monotonic if connected else 0.0,
        )

    def actions(self) -> dict[str, ActionSpec]:
        return {
            "character_build": ActionSpec(
                description=(
                    "Inspect the Hero's level, attributes and all 21 skills to give "
                    "grounded advice on what to train next."
                ),
                parameters={"type": "object", "properties": {}, "additionalProperties": False},
                read_only=True,
            ),
        }

    async def perform(self, name: str, arguments: dict) -> dict:
        if not self._connected():
            return {"status": "unavailable", "detail": "Oblivion Remastered is not connected."}
        if name == "character_build":
            return self._character_build(self.reader.state)
        return {"status": "unknown", "detail": f"Unknown Oblivion query: {name}"}

    def _character_build(self, state: OblivionState) -> dict:
        skills_out: dict[str, float] = {}
        details: dict[str, dict] = {}
        for key, value in state.skills.items():
            info = self._skills.get(key, {})
            label = str(info.get("label", key))
            skills_out[label] = value
            details[label] = {
                "attribute": info.get("attribute", ""),
                "specialization": info.get("specialization", ""),
            }
        return {
            "status": "done",
            "detail": f"Level {state.level} build retrieved.",
            "level": state.level,
            "gold": state.gold,
            "attributes": dict(state.attributes),
            "skills": skills_out,
            "skill_details": details,
            "fame": state.fame,
            "infamy": state.infamy,
            "bounty": state.bounty,
            "ready_to_level": state.ready_to_level,
        }

    def tools(self) -> list:
        return []

    async def aclose(self) -> None:
        self.closed = True
