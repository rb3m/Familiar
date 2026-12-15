"""Event detection for Fallout: New Vegas telemetry transitions."""

import time
from dataclasses import dataclass
from datetime import UTC, datetime

from familiar.interfaces import GameEvent, load_data

from .geo import MarkerMap, cell_location_available, region_name
from .telemetry import FactionStanding, FnvState, ItemPickup, PartyMember


@dataclass
class _CombatTracker:
    active: bool = False
    last_tick_at: float = 0.0
    was_paused: bool = False
    active_duration_s: float = 0.0
    start_hp_pct: float = 100.0
    min_hp_pct: float = 100.0
    min_party_hp_pct: float = 100.0
    start_kills: int = 0


class EventDetector:
    """Turns FNV telemetry snapshots and item pickups into Familiar GameEvents."""

    def __init__(self, *, clock=time.monotonic) -> None:
        self._clock = clock
        self._rules = load_data("familiar_fnv", "rules").value
        self._map = MarkerMap()
        self._last_arrival: dict[tuple[str, float, float, int], float] = {}
        self._companions = load_data("familiar_fnv", "companions").value.get("companions", {})
        self._skills = load_data("familiar_fnv", "skills").value.get("skills", {})
        self._stance_guidance = load_data("familiar_fnv", "factions").value.get(
            "stance_guidance", {}
        )
        self._seeded = False
        self._session_id = ""
        self._prev: FnvState | None = None
        self._player_low = False
        self._party_low: set[str] = set()
        self._combat = _CombatTracker()
        self._last_big_item_at = 0.0
        self._deferred: list[GameEvent] = []
        self._pending_pickups: list[ItemPickup] = []

    def reset(self) -> None:
        """Clear session state on disconnect, stale telemetry, or save reload."""
        self._seeded = False
        self._session_id = ""
        self._prev = None
        self._player_low = False
        self._party_low.clear()
        self._combat = _CombatTracker()
        self._deferred.clear()
        self._pending_pickups.clear()
        self._last_arrival.clear()

    def is_quiet_menu(self, menu_mode: int) -> bool:
        return menu_mode in self._rules["quiet_menu_modes"]

    def is_silent_menu(self, menu_mode: int) -> bool:
        """True when the quiet menu should also silence banter."""
        banter = self._rules.get("banter_menu_modes", [])
        return self.is_quiet_menu(menu_mode) and menu_mode not in banter

    def is_dialogue(self, menu_mode: int) -> bool:
        return menu_mode in self._rules["dialogue_menu_modes"]

    def update(self, state: FnvState, pickups: list[ItemPickup]) -> list[GameEvent]:
        if not state.connected:
            self.reset()
            return []
        now_dt = datetime.now(UTC)
        now_mono = self._clock()
        if self._seeded and state.session_id and state.session_id != self._session_id:
            self.reset()
        if not self._seeded:
            self._pending_pickups.extend(pickups)
            self._seed(state, now_mono)
            return []

        all_pickups = [*self._pending_pickups, *pickups]
        self._pending_pickups.clear()

        events: list[GameEvent] = []
        self._check_player_health(state, now_dt, events)
        self._check_party_health(state, now_dt, events)
        self._check_combat(state, now_mono, now_dt, events)
        self._check_level_up(state, now_dt, events)
        self._check_quest_completed(state, now_dt, events)
        self._check_reputation(state, now_dt, events)
        self._check_party_roster(state, now_dt, events)
        self._check_location(state, now_dt, events)
        self._check_landmarks(state, now_mono, now_dt, events)
        self._check_radio(state, now_dt, events)
        self._check_pickups(all_pickups, now_mono, now_dt, events)
        self._prev = state

        if self.is_quiet_menu(state.menu_mode):
            self._deferred.extend(ev for ev in events if ev.priority != "critical")
            return [ev for ev in events if ev.priority == "critical"]
        if not self._deferred:
            return events
        flushed = [*self._deferred, *events]
        self._deferred.clear()
        return flushed

    def _seed(self, state: FnvState, now_mono: float) -> None:
        self._seeded = True
        self._session_id = state.session_id
        self._prev = state
        self._player_low = state.hp_pct <= self._rules["player_low_hp_pct"]
        self._party_low = {
            member.name
            for member in state.party
            if not member.dead and member.hp_pct <= self._rules["party_low_hp_pct"]
        }
        if state.in_combat:
            self._start_combat(state, now_mono)

    def _check_player_health(
        self, state: FnvState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        if state.max_hp <= 0:
            return
        if self._player_low and state.hp_pct >= self._rules["player_recover_hp_pct"]:
            self._player_low = False
            return
        if self._player_low or state.hp_pct > self._rules["player_low_hp_pct"]:
            return
        self._player_low = True
        events.append(
            GameEvent(
                kind="player_low_health",
                priority="critical",
                data={
                    "summary": f"The Courier is badly hurt at {state.hp_pct:.0f}% health.",
                    "hp_pct": round(state.hp_pct),
                    "ttl_s": 20,
                },
                timestamp=now_dt,
            )
        )

    def _check_party_health(
        self, state: FnvState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        active_names = {member.name for member in state.party}
        self._party_low.intersection_update(active_names)
        for member in state.party:
            self._check_one_member_health(member, now_dt, events)

    def _check_one_member_health(
        self, member: PartyMember, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        if member.dead or member.max_hp <= 0:
            self._party_low.discard(member.name)
            return
        if member.name in self._party_low and member.hp_pct >= self._rules["party_recover_hp_pct"]:
            self._party_low.discard(member.name)
            return
        if member.name in self._party_low or member.hp_pct > self._rules["party_low_hp_pct"]:
            return
        self._party_low.add(member.name)
        events.append(
            GameEvent(
                kind="party_low_health",
                priority="critical",
                data={
                    "summary": (
                        f"Party member {member.name} is low on health ({member.hp_pct:.0f}%)."
                    ),
                    "companion": member.name,
                    "hp_pct": round(member.hp_pct),
                    "ttl_s": 25,
                },
                timestamp=now_dt,
            )
        )

    def _start_combat(self, state: FnvState, now_mono: float) -> None:
        party_min = min((m.hp_pct for m in state.party if not m.dead), default=100.0)
        self._combat = _CombatTracker(
            active=True,
            last_tick_at=now_mono,
            was_paused=self.is_quiet_menu(state.menu_mode),
            active_duration_s=0.0,
            start_hp_pct=state.hp_pct,
            min_hp_pct=state.hp_pct,
            min_party_hp_pct=party_min,
            start_kills=state.kills,
        )

    def _update_combat_samples(self, state: FnvState, now_mono: float) -> None:
        delta = max(0.0, now_mono - self._combat.last_tick_at)
        paused_now = self.is_quiet_menu(state.menu_mode)
        if not self._combat.was_paused and not paused_now:
            self._combat.active_duration_s += delta
        self._combat.last_tick_at = now_mono
        self._combat.was_paused = paused_now
        self._combat.min_hp_pct = min(self._combat.min_hp_pct, state.hp_pct)
        party_min = min((m.hp_pct for m in state.party if not m.dead), default=100.0)
        self._combat.min_party_hp_pct = min(self._combat.min_party_hp_pct, party_min)

    def _check_combat(
        self, state: FnvState, now_mono: float, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        if state.in_combat and not self._combat.active:
            self._start_combat(state, now_mono)
            return
        if state.in_combat and self._combat.active:
            self._update_combat_samples(state, now_mono)
            return
        if not self._combat.active:
            return
        self._update_combat_samples(state, now_mono)
        self._finish_combat(state, now_dt, events)

    def _finish_combat(self, state: FnvState, now_dt: datetime, events: list[GameEvent]) -> None:
        tracker = self._combat
        self._combat = _CombatTracker()
        if state.hp <= 0:
            return
        duration_s = tracker.active_duration_s
        hp_lost = max(0.0, tracker.start_hp_pct - tracker.min_hp_pct)
        kills = max(0, state.kills - tracker.start_kills)
        hard = (
            hp_lost >= self._rules["hard_battle_min_hp_loss_pct"]
            or tracker.min_hp_pct <= self._rules["hard_battle_low_hp_pct"]
            or kills >= self._rules["hard_battle_min_kills"]
            or duration_s >= self._rules["hard_battle_min_duration_s"]
            or tracker.min_party_hp_pct <= self._rules["hard_battle_party_low_hp_pct"]
        )
        if not hard:
            return
        facts = [
            f"Lowest Courier health during the fight: {tracker.min_hp_pct:.0f}%.",
            f"Enemies killed in the fight: {kills}.",
            f"Active combat lasted about {duration_s:.0f} seconds.",
        ]
        if state.cell:
            facts.append(f"Location: {state.cell}.")
        events.append(
            GameEvent(
                kind="hard_battle_survived",
                priority="notable",
                data={
                    "summary": (
                        f"Survived a tough fight in {state.cell or 'the wasteland'} "
                        f"({kills} felled, lowest health {tracker.min_hp_pct:.0f}%)."
                    ),
                    "facts": facts,
                    "kills": kills,
                    "min_hp_pct": round(tracker.min_hp_pct),
                    "memory_salience": 0.65,
                    "ttl_s": 60,
                },
                timestamp=now_dt,
            )
        )

    def _check_level_up(self, state: FnvState, now_dt: datetime, events: list[GameEvent]) -> None:
        assert self._prev is not None
        if state.level <= self._prev.level:
            return
        top_skills = sorted(state.skills.items(), key=lambda item: item[1], reverse=True)[:5]
        low_skills = sorted(state.skills.items(), key=lambda item: item[1])[:4]
        facts = [
            "Current top skills: "
            + ", ".join(f"{self._skill_label(k)} {v}" for k, v in top_skills)
            + ".",
            "Lowest skills: "
            + ", ".join(f"{self._skill_label(k)} {v}" for k, v in low_skills)
            + ".",
        ]
        if state.weapon:
            facts.append(f"Equipped weapon: {state.weapon}.")
        facts.append(
            "Give brief, practical advice on 1-2 skills worth raising next based on these stats."
        )
        events.append(
            GameEvent(
                kind="level_up",
                priority="notable",
                data={
                    "summary": f"The Courier reached level {state.level}!",
                    "level": state.level,
                    "facts": facts,
                    "memory_salience": 0.7,
                    "ttl_s": 90,
                },
                timestamp=now_dt,
            )
        )

    def _skill_label(self, key: str) -> str:
        entry = self._skills.get(key, {})
        return str(entry.get("label", key))

    def _check_quest_completed(
        self, state: FnvState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        if state.quests_completed <= self._prev.quests_completed:
            return
        events.append(
            GameEvent(
                kind="quest_completed",
                priority="notable",
                data={
                    "summary": "The Courier completed a mission.",
                    "quests_completed": state.quests_completed,
                    "memory_salience": 0.85,
                    "ttl_s": 90,
                },
                timestamp=now_dt,
            )
        )

    def _check_reputation(self, state: FnvState, now_dt: datetime, events: list[GameEvent]) -> None:
        assert self._prev is not None
        prev_map = {f.name: f for f in self._prev.factions}
        for faction in state.factions:
            old = prev_map.get(faction.name)
            if old and old.label == faction.label:
                continue
            self._emit_reputation_event(faction, old, now_dt, events)

    def _emit_reputation_event(
        self,
        faction: FactionStanding,
        old: FactionStanding | None,
        now_dt: datetime,
        events: list[GameEvent],
    ) -> None:
        if faction.label == "Neutral":
            return
        guidance = self._stance_guidance.get(faction.stance, "")
        old_label = old.label if old else "Neutral"
        events.append(
            GameEvent(
                kind="reputation_changed",
                priority="notable",
                data={
                    "summary": (
                        f"Standing with {faction.name} is now {faction.label} (was {old_label})."
                    ),
                    "faction": faction.name,
                    "tier": faction.label,
                    "stance": faction.stance,
                    "facts": [guidance] if guidance else [],
                    "memory_salience": 0.75,
                    "ttl_s": 75,
                },
                timestamp=now_dt,
            )
        )

    def _check_party_roster(
        self, state: FnvState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        prev_names = {m.name for m in self._prev.party}
        curr_names = {m.name for m in state.party}
        for name in sorted(curr_names - prev_names):
            info = self._companions.get(name, {})
            facts = [info["role"]] if info.get("role") else []
            facts.append(
                "Form your own in-character opinion of this party member; "
                "do not stay blandly neutral."
            )
            events.append(
                GameEvent(
                    kind="party_joined",
                    priority="notable",
                    data={
                        "summary": f"{name} joined the party.",
                        "companion": name,
                        "facts": facts,
                        "memory_salience": 0.7,
                        "ttl_s": 75,
                    },
                    timestamp=now_dt,
                )
            )
        for name in sorted(prev_names - curr_names):
            events.append(
                GameEvent(
                    kind="party_left",
                    priority="notable",
                    data={
                        "summary": f"{name} left the party.",
                        "companion": name,
                        "memory_salience": 0.5,
                        "ttl_s": 60,
                    },
                    timestamp=now_dt,
                )
            )

    def _check_location(self, state: FnvState, now_dt: datetime, events: list[GameEvent]) -> None:
        assert self._prev is not None
        if not cell_location_available(state):
            return
        if not state.cell or state.cell == self._prev.cell:
            return
        region = region_name(state)
        events.append(
            GameEvent(
                kind="location_changed",
                priority="ambient",
                data={
                    "summary": f"Entered {state.cell} ({region}).",
                    "place": state.cell,
                    "region": region,
                    "memory_salience": 0.5,
                    "memory_arrival": True,
                    "ttl_s": 45,
                },
                timestamp=now_dt,
            )
        )

    def _check_landmarks(
        self, state: FnvState, now_mono: float, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        prev = self._prev
        assert prev is not None
        radius = self._map.arrival_radius_m
        nearby = self._map.nearby(state, radius)
        same_world = (state.world_id, state.worldspace) == (prev.world_id, prev.worldspace)
        discovery = self._discovery_event(state, prev, same_world, now_dt)
        if discovery is not None:
            events.append(discovery)
        if not same_world or prev.in_interior or prev.position is None:
            return
        for item in nearby:
            if not item.named or self._map.measure(prev.position, item.marker).distance_m <= radius:
                continue
            key = (state.world_id or state.worldspace, *item.marker.key)
            if now_mono - self._last_arrival.get(key, -float("inf")) < self._map.cooldown_s:
                continue
            self._last_arrival[key] = now_mono
            events.append(
                GameEvent(
                    kind="landmark_nearby",
                    priority="ambient",
                    data={
                        "summary": f"The Courier is approaching {item.marker.name}.",
                        "place": item.marker.name,
                        "region": region_name(state),
                        "memory_arrival": True,
                        "ttl_s": 45,
                    },
                    timestamp=now_dt,
                )
            )

    def _discovery_event(
        self, state: FnvState, prev: FnvState, same_world: bool, now_dt: datetime
    ) -> GameEvent | None:
        count = state.locations_discovered
        if count is None or prev.locations_discovered is None or count <= prev.locations_discovered:
            return None
        known = [
            item
            for item in self._map.nearby(state, float("inf"))
            if item.named and item.marker.visible >= 2
        ]
        previous_visibility = (
            {marker.key: marker.visible for marker in prev.markers} if same_world else {}
        )
        flipped = next(
            (item for item in known if previous_visibility.get(item.marker.key, 2) < 2),
            None,
        )
        close = next(
            (item for item in known if item.distance_m <= self._map.arrival_radius_m),
            None,
        )
        landmark = flipped or close
        place = {"place": landmark.marker.name} if landmark else {}
        label = landmark.marker.name if landmark else "a new location"
        return GameEvent(
            kind="location_discovered",
            priority="notable",
            data={
                "summary": f"The Courier discovered {label}.",
                "locations_discovered": count,
                "memory_salience": 0.65,
                "ttl_s": 60,
                **place,
            },
            timestamp=now_dt,
        )

    def _check_radio(self, state: FnvState, now_dt: datetime, events: list[GameEvent]) -> None:
        assert self._prev is not None
        if not state.radio or state.radio == self._prev.radio:
            return
        stations = self._rules.get("radio_stations", {})
        meta = stations.get(state.radio, {})
        facts = [meta["note"]] if meta.get("note") else []
        events.append(
            GameEvent(
                kind="radio_tuned",
                priority="ambient",
                data={
                    "summary": f"Tuned the Pip-Boy radio to {state.radio}.",
                    "station": state.radio,
                    "host": meta.get("host", "none"),
                    "facts": facts,
                    "ttl_s": 45,
                },
                timestamp=now_dt,
            )
        )

    def _check_pickups(
        self,
        pickups: list[ItemPickup],
        now_mono: float,
        now_dt: datetime,
        events: list[GameEvent],
    ) -> None:
        ignored = {name.lower() for name in self._rules.get("big_item_ignore_names", [])}
        min_val = int(self._rules["big_item_min_value"])
        cooldown = float(self._rules["big_item_cooldown_s"])
        best: ItemPickup | None = None
        for item in pickups:
            if item.value < min_val or item.name.lower() in ignored:
                continue
            if best is None or item.value > best.value:
                best = item
        if best is None:
            return
        if (now_mono - self._last_big_item_at) < cooldown:
            return
        self._last_big_item_at = now_mono
        events.append(
            GameEvent(
                kind="big_item_found",
                priority="notable",
                data={
                    "summary": (
                        f"Found a high-value {best.item_type}: {best.name} "
                        f"(worth {best.value} caps)."
                    ),
                    "item": best.name,
                    "value": best.value,
                    "item_type": best.item_type,
                    "memory_salience": 0.6,
                    "ttl_s": 60,
                },
                timestamp=now_dt,
            )
        )
