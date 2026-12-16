"""Event detection for Subnautica telemetry transitions and plugin events."""

import math
import time
from datetime import UTC, datetime

from familiar.interfaces import GameEvent, load_data

from .telemetry import SubnauticaEvent, SubnauticaState

# The brief's urgency words mapped onto GameEvent's three priorities.
_PRIORITY = {"critical": "critical", "high": "notable", "normal": "notable", "low": "ambient"}
_DEFAULT_TTL_S = 45
_LEVIATHAN_SCAN_TIERS = {"leviathan", "passive_leviathan"}


def _num(value: str, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _field(event: SubnauticaEvent, index: int, default: str = "") -> str:
    return event.fields[index] if index < len(event.fields) else default


def _biome_key(biome: str) -> str:
    return biome.lower().split("_", 1)[0]


class EventDetector:
    """Turns Subnautica telemetry snapshots into Familiar GameEvents."""

    def __init__(self, *, clock=time.monotonic) -> None:
        self._clock = clock
        self._rules = load_data("familiar_subnautica", "rules").value
        self._biomes = load_data("familiar_subnautica", "biomes").value.get("biomes", {})
        self._creatures = load_data("familiar_subnautica", "creatures").value.get("creatures", {})
        self._foods = load_data("familiar_subnautica", "foods").value.get("foods", {})
        self._deferred: list[tuple[float, GameEvent]] = []
        self.reset()

    def reset(self) -> None:
        """Clear session state on disconnect, stale telemetry, or save reload."""
        self._seeded = False
        self._session_id = ""
        self._counter = 0
        self._latched: set[str] = set()
        self._last_at: dict[str, float] = {}
        self._seen_keys: dict[str, float] = {}
        self._biome_seen: dict[str, float] = {}
        self._current_biome = ""
        self._candidate_biome = ""
        self._candidate_since = 0.0
        self._fins_since: float | None = None
        self._deferred.clear()

    def update(
        self, state: SubnauticaState, new_events: tuple[SubnauticaEvent, ...] = ()
    ) -> list[GameEvent]:
        if not state.connected:
            self.reset()
            return []
        if self._seeded and state.session_id and state.session_id != self._session_id:
            self.reset()
        now = self._clock()
        if not self._seeded:
            self._seed(state, now)
            return []

        events: list[GameEvent] = []
        self._check_plugin_events(state, new_events, now, events)
        self._check_fins_on_land(state, now, events)
        self._check_vitals(state, events)
        self._check_vehicles(state, events)
        self._check_biome(state, now, events)
        return self._apply_quiet(state, now, events)

    # -- lifecycle ---------------------------------------------------------------------------

    def _seed(self, state: SubnauticaState, now: float) -> None:
        """Latch whatever is already true so a reload doesn't announce old trouble."""
        self._seeded = True
        self._session_id = state.session_id
        self._current_biome = _biome_key(state.biome)
        if self._current_biome:
            self._biome_seen[self._current_biome] = now
        scratch: list[GameEvent] = []
        self._check_vitals(state, scratch)
        self._check_vehicles(state, scratch)
        self._counter = 0

    def _apply_quiet(
        self, state: SubnauticaState, now: float, events: list[GameEvent]
    ) -> list[GameEvent]:
        quiet = state.quiet
        if quiet.paused or quiet.subtitles_queued or quiet.voice_playing:
            self._deferred.extend((now, ev) for ev in events if ev.priority != "critical")
            return [ev for ev in events if ev.priority == "critical"]
        flushed = [ev for at, ev in self._deferred if now - at <= ev.data["ttl_s"]]
        self._deferred.clear()
        return [*flushed, *events]

    # -- helpers -----------------------------------------------------------------------------

    def _make(self, kind: str, priority: str, summary: str, facts: list[str], **data) -> GameEvent:
        self._counter += 1
        payload = {
            "id": f"subnautica-{self._session_id}-{self._counter}",
            "summary": summary,
            "facts": facts,
            "ttl_s": _DEFAULT_TTL_S,
            **data,
        }
        return GameEvent(
            kind=kind,
            priority=_PRIORITY[priority],
            data=payload,
            timestamp=datetime.now(UTC),
        )

    def _cooled(self, key: str, cooldown_s: float, now: float) -> bool:
        """True (and stamps the time) when `key` is off cooldown."""
        if now - self._last_at.get(key, -math.inf) < cooldown_s:
            return False
        self._last_at[key] = now
        return True

    def _latch(self, key: str, tripped: bool, recovered: bool) -> bool:
        """Hysteresis latch: True only on the frame the condition newly trips."""
        if key in self._latched:
            if recovered:
                self._latched.discard(key)
            return False
        if not tripped:
            return False
        self._latched.add(key)
        return True

    def _clear_latches(self, *keys: str) -> None:
        self._latched.difference_update(keys)

    # -- plugin events -----------------------------------------------------------------------

    def _check_plugin_events(
        self,
        state: SubnauticaState,
        new_events: tuple[SubnauticaEvent, ...],
        now: float,
        events: list[GameEvent],
    ) -> None:
        handlers = {
            "damage": self._on_damage,
            "voice": self._on_voice,
            "eat": self._on_eat,
            "scan": self._on_scan,
            "encyclopedia": self._on_encyclopedia,
        }
        for raw in new_events:
            handler = handlers.get(raw.kind)
            event = handler(raw, now) if handler else None
            if event is not None:
                events.append(event)

    def _creature(self, dealer: str) -> tuple[str, str]:
        entry = self._creatures.get(dealer, {})
        return str(entry.get("name", dealer)), str(entry.get("tier", ""))

    def _on_damage(self, raw: SubnauticaEvent, now: float) -> GameEvent | None:
        target, dealer, damage_type = (_field(raw, i) for i in range(3))
        amount = _num(_field(raw, 3))
        name, tier = self._creature(dealer)
        if tier == "leviathan":
            return self._leviathan_attack(target, name, amount, now)
        if tier == "passive_leviathan":
            return None
        if damage_type == "Collide" and target in self._rules["vehicle_targets"]:
            return self._vehicle_bump(target, dealer, name, amount, now)
        if dealer == "none" or damage_type == "Collide":
            return None
        return self._creature_attack(target, name, damage_type, amount, now)

    def _leviathan_attack(
        self, target: str, name: str, amount: float, now: float
    ) -> GameEvent | None:
        if not self._cooled("leviathan_attack", self._rules["leviathan_attack_cooldown_s"], now):
            return None
        return self._make(
            "leviathan_attack",
            "critical",
            f"A {name} is attacking the {target}!",
            [f"The attacker is a {name}.", f"It dealt about {amount:.0f} damage to the {target}."],
            creature=name,
            target=target,
            damage=round(amount),
            ttl_s=15,
        )

    def _vehicle_bump(
        self, target: str, dealer: str, name: str, amount: float, now: float
    ) -> GameEvent | None:
        if amount < self._rules["bump_min_damage"]:
            return None
        if not self._cooled("vehicle_bump", self._rules["bump_cooldown_s"], now):
            return None
        hit = f"hit a {name}" if dealer != "none" else "scraped terrain or an object"
        return self._make(
            "vehicle_bump",
            "normal",
            f"The {target} {hit}.",
            [f"The {target} took about {amount:.0f} collision damage."],
            target=target,
            creature=name if dealer != "none" else "",
            damage=round(amount),
            ttl_s=20,
        )

    def _creature_attack(
        self, target: str, name: str, damage_type: str, amount: float, now: float
    ) -> GameEvent | None:
        if not self._cooled("creature_attack", self._rules["creature_attack_cooldown_s"], now):
            return None
        return self._make(
            "creature_attack",
            "high",
            f"A {name} is attacking the {target}.",
            [f"{damage_type} damage of about {amount:.0f} from a {name}."],
            creature=name,
            target=target,
            damage=round(amount),
            ttl_s=20,
        )

    def _on_voice(self, raw: SubnauticaEvent, now: float) -> GameEvent | None:
        text, category = _field(raw, 0), _field(raw, 1)
        if not category.startswith("cyclops_welcome"):
            return None
        if not self._cooled("cyclops_welcome", self._rules["cyclops_welcome_cooldown_s"], now):
            return None
        variant = {
            "cyclops_welcome_issue": "a welcome that also reports a problem with the ship",
            "cyclops_welcome_emergency": "an emergency welcome",
        }.get(category, "its usual welcome")
        return self._make(
            "cyclops_welcome",
            "normal",
            "The Cyclops greeted the captain aboard.",
            [
                f'The Cyclops just announced "{text or "Welcome aboard, Captain"}" '
                f"({variant}). Fine to mock or echo it.",
            ],
            category=category,
            ttl_s=20,
        )

    def _on_eat(self, raw: SubnauticaEvent, now: float) -> GameEvent | None:
        tech, display = _field(raw, 0), _field(raw, 1)
        food, water = _num(_field(raw, 2)), _num(_field(raw, 3))
        rotten = _field(raw, 4) == "1"
        info = self._foods.get(tech, {})
        bypass_cooldown = rotten or bool(info.get("notable", False))
        if not bypass_cooldown and not self._cooled("eat", self._rules["eat_cooldown_s"], now):
            return None
        note = str(info.get("note", display or tech))
        facts = [f"Consumed {note}.", f"Food {food:+.0f}, water {water:+.0f}."]
        if rotten:
            facts.append("It was rotten.")
        verb = "drank" if water > food else "ate"
        return self._make(
            "ate_food",
            "normal" if bypass_cooldown or food > 0 else "low",
            f"The captain {verb} {note}" + (" (rotten)." if rotten else "."),
            facts,
            item=display or tech,
            food=food,
            water=water,
            rotten=rotten,
            ttl_s=15,
        )

    def _dedupe_scan(self, key: str, creature_tier: str, now: float) -> bool:
        """True when this scan/databank key should be dropped."""
        if now - self._seen_keys.get(key, -math.inf) < self._rules["scan_dedupe_s"]:
            return True
        self._seen_keys[key] = now
        if creature_tier in _LEVIATHAN_SCAN_TIERS:
            return False
        return not self._cooled("scan", self._rules["scan_cooldown_s"], now)

    def _scan_event(self, key: str, title: str, facts: list[str], **data) -> GameEvent | None:
        name, tier = self._creature(key)
        if self._dedupe_scan(f"scan:{key.lower()}", tier, self._clock()):
            return None
        label = title or name
        return self._make(
            "scanned",
            "high" if tier in _LEVIATHAN_SCAN_TIERS else "normal",
            f"Scanned {label}.",
            facts,
            item=label,
            creature_tier=tier,
            ttl_s=18,
            **data,
        )

    def _on_scan(self, raw: SubnauticaEvent, now: float) -> GameEvent | None:
        tech, title = _field(raw, 0), _field(raw, 1)
        unlocked, total, complete = _field(raw, 2), _field(raw, 3), _field(raw, 4) == "1"
        facts = [f"Scanned {title or tech}."]
        if _num(total) > 0:
            facts.append(f"Fragments unlocked: {unlocked} of {total}.")
        if complete:
            facts.append("The databank entry is now complete.")
        return self._scan_event(tech, title, facts, complete=complete)

    def _on_encyclopedia(self, raw: SubnauticaEvent, now: float) -> GameEvent | None:
        key, title = _field(raw, 0), _field(raw, 1)
        if not key or title.startswith("Ency_"):
            return None
        return self._scan_event(
            key, title, [f"Databank entry unlocked: {title or key}."], databank=True
        )

    # -- fins on land ------------------------------------------------------------------------

    def _wearing_fins_on_land(self, state: SubnauticaState) -> bool:
        return (
            not state.underwater
            and not state.base.inside
            and state.vehicle is None
            and state.motor_mode in ("Walk", "Run")
            and state.equipment.foots in self._rules["fin_tech_types"]
        )

    def _check_fins_on_land(
        self, state: SubnauticaState, now: float, events: list[GameEvent]
    ) -> None:
        if not self._wearing_fins_on_land(state):
            self._fins_since = None
            return
        if self._fins_since is None:
            self._fins_since = now
            return
        if now - self._fins_since < self._rules["fins_on_land_settle_s"]:
            return
        if not self._cooled("fins_on_land", self._rules["fins_on_land_repeat_s"], now):
            return
        events.append(
            self._make(
                "fins_on_land",
                "low",
                "The captain is waddling around on dry land in swim fins.",
                [f"Footwear: {state.equipment.foots}.", "Walking on land with fins is comical."],
                ttl_s=25,
            )
        )

    # -- vitals and hazards ------------------------------------------------------------------

    def _check_vitals(self, state: SubnauticaState, events: list[GameEvent]) -> None:
        mode = state.game_mode
        if mode not in self._rules["invulnerable_modes"]:
            self._check_health(state, events)
            self._check_oxygen(state, events)
        if mode not in self._rules["survival_skip_modes"]:
            self._check_hunger_thirst(state, events)

    def _check_health(self, state: SubnauticaState, events: list[GameEvent]) -> None:
        if state.max_hp <= 0:
            return
        rules = self._rules
        tripped = state.hp_pct <= rules["low_hp_pct"]
        if not self._latch("hp", tripped, state.hp_pct >= rules["recover_hp_pct"]):
            return
        events.append(
            self._make(
                "low_health",
                "critical",
                f"The captain is badly hurt at {state.hp_pct:.0f}% health.",
                [f"Health is {state.hp_pct:.0f}%."],
                hp_pct=round(state.hp_pct),
                ttl_s=20,
            )
        )

    def _check_oxygen(self, state: SubnauticaState, events: list[GameEvent]) -> None:
        breathing_water = state.underwater and not state.base.inside and state.vehicle is None
        if not breathing_water or state.max_o2 <= 0:
            self._clear_latches("o2_low", "o2_critical")
            return
        rules = self._rules
        recovered = state.o2 >= rules["recover_o2_s"]
        critical = self._latch("o2_critical", state.o2 <= rules["critical_o2_s"], recovered)
        low = self._latch("o2_low", state.o2 <= rules["low_o2_s"], recovered)
        if not (critical or low):
            return
        events.append(
            self._make(
                "low_oxygen",
                "critical" if critical else "high",
                f"Only {state.o2:.0f} seconds of breath left at {state.depth_m:.0f} metres.",
                [f"Oxygen left: {state.o2:.0f} seconds.", f"Depth: {state.depth_m:.0f} metres."],
                o2_s=round(state.o2),
                depth_m=round(state.depth_m),
                ttl_s=15,
            )
        )

    def _check_hunger_thirst(self, state: SubnauticaState, events: list[GameEvent]) -> None:
        rules = self._rules
        for stat, value in (("food", state.food), ("water", state.water)):
            tripped = value <= rules[f"low_{stat}"]
            if not self._latch(stat, tripped, value >= rules[f"recover_{stat}"]):
                continue
            events.append(
                self._make(
                    f"low_{stat}",
                    "high",
                    f"The captain's {stat} is running low ({value:.0f}).",
                    [f"{stat.capitalize()} level: {value:.0f}."],
                    value=round(value),
                )
            )

    def _crush_margin(self, state: SubnauticaState) -> tuple[str, float] | None:
        """Metres left before crush depth for the hull the player is in, if known."""
        if state.vehicle is not None and state.vehicle.crush_depth_m > 0:
            return state.vehicle.kind, state.vehicle.crush_depth_m - state.vehicle.depth_m
        crush_depth = getattr(state.cyclops, "crush_depth_m", 0.0)
        if state.cyclops is not None and crush_depth > 0:
            return "cyclops", crush_depth - state.depth_m
        return None

    def _check_vehicles(self, state: SubnauticaState, events: list[GameEvent]) -> None:
        self._check_crush(state, events)
        self._check_cyclops_damage(state, events)
        self._check_hull_power(state, events)

    def _check_crush(self, state: SubnauticaState, events: list[GameEvent]) -> None:
        found = self._crush_margin(state)
        if found is None:
            self._clear_latches("crush_warn", "crush_exceeded")
            return
        hull, margin = found
        rules = self._rules
        recovered = margin >= rules["crush_recover_margin_m"]
        exceeded = self._latch("crush_exceeded", margin <= 0, margin > 0)
        warned = self._latch("crush_warn", margin <= rules["crush_margin_warn_m"], recovered)
        if not (exceeded or warned):
            return
        summary = (
            f"The {hull} is past its crush depth!"
            if exceeded
            else f"The {hull} is only {margin:.0f} metres from its crush depth."
        )
        events.append(
            self._make(
                "crush_depth",
                "critical" if exceeded else "high",
                summary,
                [f"Crush depth margin: {margin:.0f} metres.", f"Hull: {hull}."],
                hull=hull,
                margin_m=round(margin),
                exceeded=exceeded,
                ttl_s=15,
            )
        )

    def _check_cyclops_damage(self, state: SubnauticaState, events: list[GameEvent]) -> None:
        cyclops = state.cyclops
        for hazard, count in (
            ("fire", cyclops.fires if cyclops else 0),
            ("leak", cyclops.leaks if cyclops else 0),
        ):
            if not self._latch(f"cyclops_{hazard}", count > 0, count == 0):
                continue
            events.append(
                self._make(
                    f"cyclops_{hazard}",
                    "critical",
                    f"The Cyclops has {count} active {hazard}{'s' if count != 1 else ''}.",
                    [f"Active {hazard}s aboard the Cyclops: {count}."],
                    count=count,
                    ttl_s=20,
                )
            )

    def _hull_power_pct(self, state: SubnauticaState) -> tuple[str, float] | None:
        if state.vehicle is not None and state.vehicle.max_power > 0:
            return state.vehicle.kind, state.vehicle.power_pct
        if state.base.is_cyclops and state.base.max_power > 0:
            return "cyclops", 100.0 * state.base.power / state.base.max_power
        return None

    def _check_hull_power(self, state: SubnauticaState, events: list[GameEvent]) -> None:
        found = self._hull_power_pct(state)
        if found is None:
            self._clear_latches("power")
            return
        hull, pct = found
        rules = self._rules
        tripped = pct <= rules["low_vehicle_power_pct"]
        if not self._latch("power", tripped, pct >= rules["recover_vehicle_power_pct"]):
            return
        events.append(
            self._make(
                "low_vehicle_power",
                "high",
                f"The {hull} is down to {pct:.0f}% power.",
                [f"Power remaining on the {hull}: {pct:.0f}%."],
                hull=hull,
                power_pct=round(pct),
            )
        )

    # -- biomes ------------------------------------------------------------------------------

    def _check_biome(self, state: SubnauticaState, now: float, events: list[GameEvent]) -> None:
        key = _biome_key(state.biome)
        if not key or key in self._rules.get("ignore_biomes", ()):
            return
        if key == self._current_biome:
            self._candidate_biome = ""
            return
        if key != self._candidate_biome:
            self._candidate_biome = key
            self._candidate_since = now
            return
        if now - self._candidate_since < self._rules["biome_settle_s"]:
            return
        self._current_biome = key
        self._candidate_biome = ""
        last_seen = self._biome_seen.get(key, -math.inf)
        self._biome_seen[key] = now
        if now - last_seen < self._rules["biome_repeat_s"]:
            return
        info = self._biomes.get(key, {})
        name = str(info.get("name", state.biome))
        danger = str(info.get("danger", "unknown"))
        facts = [f"Entered {name}.", f"Danger level: {danger}."]
        if info.get("note"):
            facts.append(str(info["note"]))
        important = key == "void" or danger == "extreme"
        events.append(
            self._make(
                "biome_entered",
                "high" if important else "normal",
                f"Entered {name}.",
                facts,
                biome=name,
                danger=danger,
                depth_m=round(state.depth_m),
                ttl_s=20,
            )
        )
