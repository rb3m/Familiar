"""Event detection for Oblivion Remastered telemetry transitions."""

import math
import random
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from familiar.interfaces import GameEvent, load_data

from .telemetry import OblivionState

_LOC_PREFIX = "LOC_FN_"
_WORD_BREAKS = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])")


def format_place_name(raw: str, overrides: dict[str, str] | None = None) -> str:
    """Turn a raw CELL value (possibly a UE5 localization key) into readable text."""
    if overrides and raw in overrides:
        return str(overrides[raw])
    if not raw.startswith(_LOC_PREFIX) and (" " in raw or "_" not in raw):
        return raw
    words = raw.removeprefix(_LOC_PREFIX).replace("_", " ")
    return " ".join(_WORD_BREAKS.sub(" ", words).split())


@dataclass
class _CombatTracker:
    active: bool = False
    last_tick_at: float = 0.0
    was_paused: bool = False
    active_duration_s: float = 0.0
    start_hp_pct: float = 100.0
    min_hp_pct: float = 100.0


class EventDetector:
    """Turns Oblivion telemetry snapshots into Familiar GameEvents."""

    def __init__(self, *, clock=time.monotonic, rng: random.Random | None = None) -> None:
        self._clock = clock
        self._rng = rng or random.Random()
        self._rules = load_data("familiar_oblivion", "rules").value
        self._place_names: dict[str, str] = dict(self._rules.get("place_names") or {})
        self._skills = load_data("familiar_oblivion", "skills").value.get("skills", {})
        self._reset_state()

    def _reset_state(self) -> None:
        self._seeded = False
        self._session_id = ""
        self._session_start = 0.0
        self._prev: OblivionState | None = None
        self._player_low = False
        self._combat = _CombatTracker()
        self._seen_places: dict[str, float] = {}
        self._current_place = ""
        self._candidate_place = ""
        self._candidate_since = 0.0
        self._last_big_gold_at = -math.inf
        self._seen_books: dict[str, float] = {}
        self._last_persuasion_seq = -1
        self._persuasion_npc = ""
        self._persuasion_delta = 0.0
        self._pending_disposition: int | None = None
        self._last_persuasion_at = -math.inf
        self._last_daydream_at = -math.inf
        self._next_calm_roll_at = 0.0
        self._deferred: list[GameEvent] = []

    def reset(self) -> None:
        """Clear session state on disconnect, stale telemetry, or save reload."""
        self._reset_state()

    def place_name(self, state: OblivionState) -> str:
        for raw in (state.cell, state.region, state.worldspace):
            if raw:
                return format_place_name(raw, self._place_names)
        return ""

    def is_quiet(self, state: OblivionState) -> bool:
        return self._menu_is_quiet(state, set(self._rules["gameplay_menu_modes"]))

    def is_silent(self, state: OblivionState) -> bool:
        """True when banter should stay silent (pause/dialogue menus, not inventory/map)."""
        allowed = set(self._rules["gameplay_menu_modes"]) | set(
            self._rules.get("banter_menu_modes", [])
        )
        return self._menu_is_quiet(state, allowed)

    def _menu_is_quiet(self, state: OblivionState, allowed: set[int]) -> bool:
        if "BookMenu" not in state.menus and state.menu_mode not in allowed:
            return True
        quiet = set(self._rules["quiet_menus"]) - {"BookMenu"}
        return any(menu in quiet for menu in state.menus)

    def update(self, state: OblivionState) -> list[GameEvent]:
        if not state.connected:
            self.reset()
            return []
        now_dt = datetime.now(UTC)
        now_mono = self._clock()
        if self._seeded and state.session_id and state.session_id != self._session_id:
            self.reset()
        if not self._seeded:
            self._seed(state, now_mono)
            return []

        events: list[GameEvent] = []
        self._check_player_health(state, now_dt, events)
        self._check_combat(state, now_mono, now_dt, events)
        self._check_ready_to_level(state, now_dt, events)
        self._check_level_up(state, now_dt, events)
        self._check_skill_milestones(state, now_dt, events)
        self._check_counters(state, now_dt, events)
        self._check_shivering_isles(state, now_dt, events)
        self._check_bounty(state, now_dt, events)
        arrived = self._check_location(state, now_mono, now_dt, events)
        self._check_gold(state, now_mono, now_dt, events)
        self._check_book(state, now_mono, now_dt, events)
        self._check_persuasion(state, now_mono, now_dt, events)
        self._check_radio_daydream(state, now_mono, now_dt, arrived, events)
        self._prev = state

        if self.is_quiet(state):
            self._deferred.extend(ev for ev in events if ev.priority != "critical")
            return [ev for ev in events if ev.priority == "critical"]
        if not self._deferred:
            return events
        flushed = [*self._deferred, *events]
        self._deferred.clear()
        return flushed

    def _seed(self, state: OblivionState, now_mono: float) -> None:
        self._seeded = True
        self._session_id = state.session_id
        self._session_start = now_mono
        self._next_calm_roll_at = now_mono + float(self._rules["radio_daydream_min_uptime_s"])
        self._prev = state
        self._player_low = state.hp_pct <= self._rules["player_low_hp_pct"]
        if state.persuasion is not None:
            self._last_persuasion_seq = state.persuasion.seq
        self._current_place = self.place_name(state)
        if self._current_place:
            self._seen_places[self._current_place] = now_mono
        if state.in_combat:
            self._start_combat(state, now_mono)

    def _skill_label(self, key: str) -> str:
        return str(self._skills.get(key, {}).get("label", key))

    @staticmethod
    def _event(kind: str, priority: str, now_dt: datetime, **data) -> GameEvent:
        return GameEvent(kind=kind, priority=priority, data=data, timestamp=now_dt)

    def _check_player_health(
        self, state: OblivionState, now_dt: datetime, events: list[GameEvent]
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
            self._event(
                "player_low_hp",
                "critical",
                now_dt,
                summary=f"The Hero of Kvatch is badly hurt at {state.hp_pct:.0f}% health.",
                hp_pct=round(state.hp_pct),
                ttl_s=20,
            )
        )

    def _start_combat(self, state: OblivionState, now_mono: float) -> None:
        self._combat = _CombatTracker(
            active=True,
            last_tick_at=now_mono,
            was_paused=self.is_quiet(state),
            start_hp_pct=state.hp_pct,
            min_hp_pct=state.hp_pct,
        )

    def _update_combat_samples(self, state: OblivionState, now_mono: float) -> None:
        delta = max(0.0, now_mono - self._combat.last_tick_at)
        paused_now = self.is_quiet(state)
        if not self._combat.was_paused and not paused_now:
            self._combat.active_duration_s += delta
        self._combat.last_tick_at = now_mono
        self._combat.was_paused = paused_now
        self._combat.min_hp_pct = min(self._combat.min_hp_pct, state.hp_pct)

    def _check_combat(
        self, state: OblivionState, now_mono: float, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        if state.in_combat and not self._combat.active:
            self._start_combat(state, now_mono)
            return
        if state.in_combat:
            self._update_combat_samples(state, now_mono)
            return
        if not self._combat.active:
            return
        self._update_combat_samples(state, now_mono)
        self._finish_combat(state, now_dt, events)

    def _finish_combat(
        self, state: OblivionState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        tracker = self._combat
        self._combat = _CombatTracker()
        if state.hp <= 0:
            return
        duration_s = tracker.active_duration_s
        hp_lost = max(0.0, tracker.start_hp_pct - tracker.min_hp_pct)
        hard = (
            hp_lost >= self._rules["hard_battle_min_hp_loss_pct"]
            or tracker.min_hp_pct <= self._rules["hard_battle_low_hp_pct"]
            or duration_s >= self._rules["hard_battle_min_duration_s"]
        )
        if not hard:
            return
        place = self.place_name(state) or "the wilds of Cyrodiil"
        events.append(
            self._event(
                "hard_battle_survived",
                "notable",
                now_dt,
                summary=(
                    f"Survived a tough fight in {place} (lowest health {tracker.min_hp_pct:.0f}%)."
                ),
                facts=[
                    f"Lowest health during the fight: {tracker.min_hp_pct:.0f}%.",
                    f"Active combat lasted about {duration_s:.0f} seconds.",
                    f"Location: {place}.",
                ],
                min_hp_pct=round(tracker.min_hp_pct),
                memory_salience=0.65,
                ttl_s=60,
            )
        )

    def _check_ready_to_level(
        self, state: OblivionState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        if self._prev.ready_to_level or not state.ready_to_level:
            return
        events.append(
            self._event(
                "ready_to_level",
                "notable",
                now_dt,
                summary="The Hero of Kvatch has trained enough to level up.",
                facts=["Remind the Hero of Kvatch to find a bed and sleep to level up."],
                level=state.level,
                ttl_s=90,
            )
        )

    def _check_level_up(
        self, state: OblivionState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        if state.level <= self._prev.level:
            return
        events.append(
            self._event(
                "level_up",
                "notable",
                now_dt,
                summary=f"The Hero of Kvatch reached level {state.level}!",
                level=state.level,
                memory_salience=0.7,
                ttl_s=90,
            )
        )

    def _check_skill_milestones(
        self, state: OblivionState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        step = float(self._rules["skill_milestone_step"])
        if step <= 0:
            return
        ranks = self._rules.get("skill_milestone_ranks") or {}
        for key, value in state.skills.items():
            prev_milestone = int(self._prev.skills.get(key, 0.0) // step)
            for crossed in range(prev_milestone + 1, int(value // step) + 1):
                label = self._skill_label(key)
                milestone = crossed * int(step)
                rank = ranks.get(milestone, "")
                suffix = f" ({rank})" if rank else ""
                events.append(
                    self._event(
                        "skill_milestone",
                        "ambient",
                        now_dt,
                        summary=f"{label} reached {milestone}{suffix}.",
                        skill=label,
                        milestone=milestone,
                        rank=rank,
                        ttl_s=45,
                    )
                )

    def _check_counters(
        self, state: OblivionState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        if state.oblivion_gates_shut > self._prev.oblivion_gates_shut:
            events.append(
                self._event(
                    "oblivion_gate_shut",
                    "notable",
                    now_dt,
                    summary=(
                        "An Oblivion gate has been shut; "
                        f"{state.oblivion_gates_shut} closed so far."
                    ),
                    gates_shut=state.oblivion_gates_shut,
                    memory_salience=0.7,
                    ttl_s=75,
                )
            )
        if state.quests_completed > self._prev.quests_completed:
            events.append(
                self._event(
                    "quest_completed",
                    "notable",
                    now_dt,
                    summary=f"A quest was completed ({state.quests_completed} done in total).",
                    quests_completed=state.quests_completed,
                    memory_salience=0.7,
                    ttl_s=75,
                )
            )

    def _check_shivering_isles(
        self, state: OblivionState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        if state.in_se_world == self._prev.in_se_world:
            return
        kind, summary = (
            ("shivering_isles_entered", "The Hero has stepped into the Shivering Isles.")
            if state.in_se_world
            else ("shivering_isles_left", "The Hero has left the Shivering Isles for Cyrodiil.")
        )
        events.append(
            self._event(kind, "notable", now_dt, summary=summary, memory_salience=0.6, ttl_s=60)
        )

    def _check_bounty(
        self, state: OblivionState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        gained = state.bounty - self._prev.bounty
        if gained <= 0 or gained < int(self._rules["bounty_min_gain"]):
            return
        events.append(
            self._event(
                "bounty_gained",
                "notable",
                now_dt,
                summary=f"The Hero earned a bounty of {gained} gold (now {state.bounty}).",
                gained=gained,
                bounty=state.bounty,
                ttl_s=60,
            )
        )

    def _check_location(
        self, state: OblivionState, now_mono: float, now_dt: datetime, events: list[GameEvent]
    ) -> bool:
        """Emit arrival events; return True when the player settled in a new place."""
        place = self.place_name(state)
        if not place:
            return False
        if place == self._current_place:
            self._candidate_place = ""
            return False
        if place != self._candidate_place:
            self._candidate_place = place
            self._candidate_since = now_mono
            return False
        if now_mono - self._candidate_since < float(self._rules["arrival_settle_s"]):
            return False
        self._current_place = place
        self._candidate_place = ""
        last_seen = self._seen_places.get(place, -math.inf)
        self._seen_places[place] = now_mono
        if now_mono - last_seen >= float(self._rules["arrival_repeat_s"]):
            events.append(
                self._event(
                    "location_arrived",
                    "ambient",
                    now_dt,
                    summary=f"Arrived at {place}.",
                    place=place,
                    memory_salience=0.5,
                    memory_arrival=True,
                    ttl_s=45,
                )
            )
        return True

    def _check_gold(
        self, state: OblivionState, now_mono: float, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        gained = state.gold - self._prev.gold
        if gained < int(self._rules["big_gold_min"]):
            return
        if now_mono - self._last_big_gold_at < float(self._rules["big_gold_cooldown_s"]):
            return
        self._last_big_gold_at = now_mono
        events.append(
            self._event(
                "big_gold",
                "ambient",
                now_dt,
                summary=f"The Hero gained {gained} gold (now {state.gold}).",
                gained=gained,
                gold=state.gold,
                ttl_s=45,
            )
        )

    def _book_teaches(self, teaches: str) -> str:
        if teaches.startswith("skill:"):
            return f"the {self._skill_label(teaches.removeprefix('skill:'))} skill"
        if teaches.startswith("spell:"):
            return f"the spell {teaches.removeprefix('spell:')}"
        if teaches in self._skills:
            return f"the {self._skill_label(teaches)} skill"
        return ""

    def _book_excerpt(self, text: str) -> str:
        limit = int(self._rules["book_excerpt_chars"])
        if limit <= 0 or len(text) <= limit:
            return text
        trimmed = text[:limit]
        cut = trimmed.rfind(" ")
        if cut > 0:
            trimmed = trimmed[:cut]
        return trimmed.rstrip()

    def _check_book(
        self, state: OblivionState, now_mono: float, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        book = state.book
        if book is None:
            return
        prev_book = self._prev.book
        if prev_book is not None and prev_book.form_id == book.form_id:
            return
        title = format_place_name(book.title)
        if title in self._rules["book_skip_titles"]:
            return
        last_seen = self._seen_books.get(book.form_id, -math.inf)
        self._seen_books[book.form_id] = now_mono
        if now_mono - last_seen < float(self._rules["book_repeat_s"]):
            return

        teaches = self._book_teaches(book.teaches)
        excerpt = self._book_excerpt(book.text)
        summary = f"The Hero is reading '{title}'"
        if teaches:
            summary += f", which teaches {teaches}"
        facts = [
            "Remark briefly on the book's content, its reputation in Cyrodiil, "
            "or what it teaches. Do not read it aloud."
        ]
        if excerpt:
            facts.append(f"Opening text of the book: {excerpt}")
        events.append(
            self._event(
                "book_opened",
                "ambient",
                now_dt,
                title=title,
                teaches=teaches,
                from_world=book.from_world,
                excerpt=excerpt,
                summary=f"{summary}.",
                facts=facts,
                ttl_s=60,
            )
        )

    def _check_persuasion(
        self, state: OblivionState, now_mono: float, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        persuasion = state.persuasion
        if persuasion is not None and persuasion.seq > self._last_persuasion_seq:
            self._last_persuasion_seq = persuasion.seq
            npc = format_place_name(persuasion.npc)
            if npc != self._persuasion_npc:
                self._persuasion_npc = npc
                self._persuasion_delta = 0.0
            self._persuasion_delta += persuasion.delta
            self._pending_disposition = persuasion.disposition

        # Score the whole conversation once dialogue closes, even if the record disappears.
        disposition = self._pending_disposition
        if disposition is None or state.menu_mode != 0 or self.is_quiet(state):
            return
        self._pending_disposition = None
        net_delta = self._persuasion_delta
        if abs(net_delta) < float(self._rules["persuasion_min_delta"]):
            return
        if now_mono - self._last_persuasion_at < float(self._rules["persuasion_cooldown_s"]):
            return
        self._persuasion_delta = 0.0
        self._last_persuasion_at = now_mono

        npc = self._persuasion_npc
        delta = round(net_delta)
        improved = net_delta > 0
        summary = f"The Hero won over {npc}" if improved else f"Persuasion backfired on {npc}"
        events.append(
            self._event(
                "persuasion_result",
                "ambient",
                now_dt,
                npc=npc,
                delta=delta,
                disposition=disposition,
                improved=improved,
                summary=f"{summary} ({delta:+d} disposition, now {disposition}).",
            )
        )

    def _daydream_roll_due(self, now_mono: float, arrived: bool) -> bool:
        """Roll on a settled arrival, or once per cooldown window during calm play."""
        if arrived:
            return True
        if now_mono < self._next_calm_roll_at:
            return False
        self._next_calm_roll_at = now_mono + float(self._rules["radio_daydream_cooldown_s"])
        return True

    def _check_radio_daydream(
        self,
        state: OblivionState,
        now_mono: float,
        now_dt: datetime,
        arrived: bool,
        events: list[GameEvent],
    ) -> None:
        if state.in_combat or self.is_quiet(state):
            return
        if now_mono - self._session_start < float(self._rules["radio_daydream_min_uptime_s"]):
            return
        if now_mono - self._last_daydream_at < float(self._rules["radio_daydream_cooldown_s"]):
            return
        if not self._daydream_roll_due(now_mono, arrived):
            return
        if self._rng.random() >= float(self._rules["radio_daydream_chance"]):
            return
        self._last_daydream_at = now_mono
        place = self.place_name(state) or "Cyrodiil"
        region = state.region or state.worldspace or "Cyrodiil"
        events.append(
            self._event(
                "radio_daydream",
                "ambient",
                now_dt,
                summary=(
                    f"Daydream: what a good idea an oldies radio station would be here in "
                    f"{place} ({region}). Wonder what Mr. New Vegas or Three Dog would make "
                    "of where we are."
                ),
                speaker="dj",
                place=place,
                region=region,
                ttl_s=45,
            )
        )
