"""Fallout: New Vegas GameAdapter, Watchable, SceneContext and read-only tools."""

import asyncio
import math
from collections import deque

from familiar.interfaces import (
    PLUGIN_API_VERSION,
    ActionSpec,
    ConfigError,
    SceneContext,
    SceneTopic,
    WatchSample,
    WatchSpec,
    load_data,
)

from .events import EventDetector
from .geo import MarkerMap, region_name
from .paths import find_paths
from .telemetry import FactionStanding, FnvState, PartyMember, TelemetryReader


def _time_of_day(hour: float) -> str:
    if 5.0 <= hour < 12.0:
        return "morning"
    if 12.0 <= hour < 17.0:
        return "afternoon"
    if 17.0 <= hour < 21.0:
        return "evening"
    return "night"


def _party_topic(member: PartyMember) -> SceneTopic | None:
    if member.dead:
        return None
    return SceneTopic(
        family="fnv_party",
        key=member.name.lower(),
        text=f"Share your own personal opinion about party member {member.name}.",
    )


def _faction_topic(faction: FactionStanding) -> SceneTopic | None:
    if faction.stance not in {"love", "hate"}:
        return None
    mood = "praising" if faction.stance == "love" else "complaining about"
    return SceneTopic(
        family="fnv_faction",
        key=faction.name.lower(),
        text=f"Riff on {mood} {faction.name} (standing: {faction.label}).",
    )


class FnvAdapter:
    """Familiar GameAdapter for Fallout: New Vegas via JIP LN NVSE Script Runner."""

    game = "fnv"
    name = "fnv"
    display_name = "Fallout: New Vegas"
    icon = "☢️"
    api_version = PLUGIN_API_VERSION
    capabilities = frozenset({"events", "snapshot"})

    def __init__(self, settings: dict) -> None:
        rules = load_data("familiar_fnv", "rules").value
        self.interval_s = float(settings.get("poll_interval_s", rules["poll_interval_s"]))
        if not math.isfinite(self.interval_s) or self.interval_s <= 0:
            raise ConfigError("poll_interval_s must be positive and finite")
        self.settings = dict(settings)
        self.paths = find_paths(settings)
        stale_after_s = float(settings.get("stale_after_s", rules["stale_after_s"]))
        self.reader = TelemetryReader(
            self.paths.telemetry_file,
            self.paths.events_file,
            stale_after_s=stale_after_s,
            markers_file=self.paths.markers_file,
        )
        self._map = MarkerMap()
        self.detector = EventDetector()
        self._companions = load_data("familiar_fnv", "companions").value.get("companions", {})
        self._skills = load_data("familiar_fnv", "skills").value.get("skills", {})
        self._rules = rules
        self.closed = False

    def _poll(self):
        state = self.reader.poll_snapshot()
        if not self.reader.fresh():
            self.detector.reset()
            return []
        pickups = self.reader.poll_pickups()
        return self.detector.update(state, pickups)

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
        return self.detector.is_silent_menu(self.reader.state.menu_mode)

    async def snapshot(self) -> dict:
        state = self.reader.state
        connected = self._connected()
        paused = self._paused()
        return {
            "connected": connected,
            "paused": paused,
            "driving": connected and not paused,
            "cell": self._map.place(state),
            "worldspace": state.worldspace,
            "level": state.level,
            "hp_pct": round(state.hp_pct),
            "rads": round(state.rads),
            "in_combat": state.in_combat,
            "active_quest": state.active_quest,
            "radio": state.radio,
            "party": [
                {"name": m.name, "hp_pct": round(m.hp_pct), "dead": m.dead} for m in state.party
            ],
        }

    def whereabouts(self) -> dict | None:
        if not self._connected():
            return None
        state = self.reader.state
        place = self._map.place(state)
        if not place:
            return None
        region = region_name(state)
        activity = f"working on {state.active_quest}" if state.active_quest else "exploring"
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
        lines = self._core_lines(state)
        self._append_party_lines(state, lines)
        self._append_faction_lines(state, lines)
        self._append_radio_line(state, lines)
        return "\n".join(lines)

    def _core_lines(self, state: FnvState) -> list[str]:
        tod = _time_of_day(state.game_hour)
        lines = [
            f"Fallout: New Vegas — {self._map.describe(state)}",
            f"Local time: {tod} ({state.game_hour:04.1f}h).",
            (
                f"Courier: Level {state.level}, HP {state.hp:.0f}/{state.max_hp:.0f} "
                f"({state.hp_pct:.0f}%), Rads {state.rads:.0f}, "
                f"Caps {state.caps}, Carry {state.carry_weight:.0f}/{state.max_carry_weight:.0f}."
            ),
        ]
        if state.weapon:
            lines.append(f"Equipped weapon: {state.weapon}.")
        if state.active_quest:
            lines.append(f"Active mission: {state.active_quest}.")
        if state.in_combat:
            lines.append("Status: Currently in combat.")
        return lines

    def _append_party_lines(self, state: FnvState, lines: list[str]) -> None:
        if not state.party:
            return
        summaries = []
        for member in state.party:
            status = "down" if member.dead else f"{member.hp_pct:.0f}% HP"
            info = self._companions.get(member.name, {})
            role = f" ({info['role']})" if info.get("role") else ""
            summaries.append(f"{member.name} [{status}]{role}")
        lines.append("Party members: " + "; ".join(summaries))
        lines.append("Form your own in-character opinions about the party members.")

    def _append_faction_lines(self, state: FnvState, lines: list[str]) -> None:
        loved = [f"{f.name} ({f.label})" for f in state.factions if f.stance == "love"]
        hated = [f"{f.name} ({f.label})" for f in state.factions if f.stance == "hate"]
        mixed = [f"{f.name} ({f.label})" for f in state.factions if f.stance == "mixed"]
        if not (loved or hated or mixed):
            return
        lines.append(
            "Faction alignment rule: warmly support factions that love the Courier, "
            "and openly dislike or distrust factions that hate the Courier."
        )
        if loved:
            lines.append("Allied/friendly factions: " + ", ".join(loved) + ".")
        if hated:
            lines.append("Hostile/disliked factions: " + ", ".join(hated) + ".")
        if mixed:
            lines.append("Complicated factions: " + ", ".join(mixed) + ".")

    def _append_radio_line(self, state: FnvState, lines: list[str]) -> None:
        if not state.radio:
            return
        meta = self._rules.get("radio_stations", {}).get(state.radio, {})
        note = f" — {meta['note']}" if meta.get("note") else ""
        lines.append(f"Pip-Boy radio: {state.radio}{note}")

    def _radio_topic(self, radio: str) -> SceneTopic | None:
        if not radio:
            return None
        meta = self._rules.get("radio_stations", {}).get(radio, {})
        host = meta.get("host", "none")
        if not host or host == "none":
            return None
        return SceneTopic(
            family="fnv_radio",
            key=radio.lower(),
            text=f"Comment on {host} and {radio} playing on the Pip-Boy.",
        )

    def scene_context(self) -> SceneContext:
        if not self._connected():
            return SceneContext(frame="", topics=())
        state = self.reader.state
        topics = [
            *(t for t in (_party_topic(m) for m in state.party) if t is not None),
            *(t for t in (_faction_topic(f) for f in state.factions) if t is not None),
        ]
        radio_topic = self._radio_topic(state.radio)
        if radio_topic is not None:
            topics.append(radio_topic)
        return SceneContext(frame=self.describe(), topics=tuple(topics))

    def watchables(self) -> dict[str, WatchSpec]:
        return {
            "health": WatchSpec("%", "Courier health percentage"),
            "radiation": WatchSpec("count", "Courier radiation in rads"),
            "carry_weight": WatchSpec("%", "Courier carry weight percentage"),
        }

    def watch_sample(self) -> WatchSample:
        state = self.reader.state
        connected = self._connected()
        return WatchSample(
            values={
                "health": state.hp_pct if connected and state.max_hp > 0 else None,
                "radiation": state.rads if connected else None,
                "carry_weight": (
                    state.carry_pct if connected and state.max_carry_weight > 0 else None
                ),
            },
            context=state.worldspace or "mojave",
            valid=connected and not self._paused(),
            predictable=False,
            timestamp=state.acquired_monotonic,
        )

    def actions(self) -> dict[str, ActionSpec]:
        return {
            "nearby_places": ActionSpec(
                description=(
                    "Find nearby Fallout: New Vegas landmarks outdoors. Gives names, categories, "
                    "distances and compass directions for map-visible places, plus anonymous "
                    "distance and direction hints for undiscovered places."
                ),
                parameters={"type": "object", "properties": {}, "additionalProperties": False},
                read_only=True,
            ),
            "character_build": ActionSpec(
                description=(
                    "Inspect the Courier's level, S.P.E.C.I.A.L., all 13 skills, and equipped "
                    "weapon to give grounded advice on which skills to raise next."
                ),
                parameters={"type": "object", "properties": {}, "additionalProperties": False},
                read_only=True,
            ),
            "party_status": ActionSpec(
                description="Inspect current Fallout: New Vegas party members and their health.",
                parameters={"type": "object", "properties": {}, "additionalProperties": False},
                read_only=True,
            ),
            "faction_standings": ActionSpec(
                description="Inspect the Courier's reputation and stance with Mojave factions.",
                parameters={"type": "object", "properties": {}, "additionalProperties": False},
                read_only=True,
            ),
        }

    async def perform(self, name: str, arguments: dict) -> dict:
        if not self._connected():
            return {"status": "unavailable", "detail": "Fallout: New Vegas is not connected."}
        state = self.reader.state
        match name:
            case "nearby_places":
                return self._map.query(state)
            case "character_build":
                skills_out = {
                    self._skills.get(k, {}).get("label", k): v for k, v in state.skills.items()
                }
                return {
                    "status": "done",
                    "detail": f"Level {state.level} build retrieved.",
                    "level": state.level,
                    "weapon": state.weapon,
                    "special": dict(state.special),
                    "skills": skills_out,
                }
            case "party_status":
                return {
                    "status": "done",
                    "detail": f"{len(state.party)} active party member(s).",
                    "party": [
                        {
                            "name": m.name,
                            "hp_pct": round(m.hp_pct),
                            "in_combat": m.in_combat,
                            "dead": m.dead,
                        }
                        for m in state.party
                    ],
                }
            case "faction_standings":
                return {
                    "status": "done",
                    "detail": f"{len(state.factions)} tracked faction(s).",
                    "factions": [
                        {"name": f.name, "tier": f.label, "stance": f.stance}
                        for f in state.factions
                    ],
                }
        return {"status": "unknown", "detail": f"Unknown FNV query: {name}"}

    def tools(self) -> list:
        return []

    async def aclose(self) -> None:
        self.closed = True
