"""Event detection for Skyrim Special Edition telemetry transitions."""

import math
import random
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from familiar.interfaces import GameEvent, load_data

from .telemetry import Book, SkyrimState


@dataclass
class _CombatTracker:
    active: bool = False
    last_tick_at: float = 0.0
    was_paused: bool = False
    active_duration_s: float = 0.0
    start_hp_pct: float = 100.0
    min_hp_pct: float = 100.0


class EventDetector:
    """Turns Skyrim telemetry snapshots into Familiar GameEvents."""

    def __init__(self, *, clock=time.monotonic, rng: random.Random | None = None) -> None:
        self._clock = clock
        self._rng = rng if rng is not None else random.Random()
        self._rules = load_data("familiar_skyrim", "rules").value
        self._skills = load_data("familiar_skyrim", "skills").value.get("skills", {})
        self._seeded = False
        self._session_id = ""
        self._prev: SkyrimState | None = None
        self._player_low = False
        self._combat = _CombatTracker()
        self._skills_at_last_level: dict[str, float] = {}
        self._seen_places: dict[str, float] = {}
        self._current_place = ""
        self._candidate_place = ""
        self._candidate_since = 0.0
        self._daydream_eligible_at = 0.0
        self._daydream_check_at = 0.0
        self._last_big_gold_at = 0.0
        self._seen_books: dict[str, float] = {}
        self._deferred: list[GameEvent] = []

    def reset(self) -> None:
        """Clear session state on disconnect, stale telemetry, or save reload."""
        self._seeded = False
        self._session_id = ""
        self._prev = None
        self._player_low = False
        self._combat = _CombatTracker()
        self._skills_at_last_level = {}
        self._seen_places.clear()
        self._current_place = ""
        self._candidate_place = ""
        self._daydream_eligible_at = 0.0
        self._daydream_check_at = 0.0
        self._seen_books.clear()
        self._deferred.clear()

    def is_quiet_menu(self, menus: tuple[str, ...]) -> bool:
        quiet = set(self._rules["quiet_menus"])
        return any(menu in quiet for menu in menus)

    def is_silent_menu(self, menus: tuple[str, ...]) -> bool:
        """True when an open quiet menu should also silence banter."""
        banter = set(self._rules.get("banter_menus", []))
        quiet = set(self._rules["quiet_menus"])
        return any(menu in quiet and menu not in banter for menu in menus)

    def is_dialogue(self, menus: tuple[str, ...]) -> bool:
        dialogue = set(self._rules.get("dialogue_menus", []))
        return any(menu in dialogue for menu in menus)

    def update(self, state: SkyrimState) -> list[GameEvent]:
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
        self._check_level_up(state, now_dt, events)
        self._check_skill_milestones(state, now_dt, events)
        self._check_dragon_souls(state, now_dt, events)
        arrived = self._check_location(state, now_mono, now_dt, events)
        self._check_gold(state, now_mono, now_dt, events)
        self._check_book(state, now_mono, now_dt, events)
        self._prev = state

        if self.is_quiet_menu(state.menus):
            self._deferred.extend(ev for ev in events if ev.priority != "critical")
            return [ev for ev in events if ev.priority == "critical"]
        self._check_radio_daydream(state, arrived, now_mono, now_dt, events)
        if not self._deferred:
            return events
        flushed = [*self._deferred, *events]
        self._deferred.clear()
        return flushed

    def _seed(self, state: SkyrimState, now_mono: float) -> None:
        self._seeded = True
        self._session_id = state.session_id
        self._prev = state
        self._player_low = state.hp_pct <= self._rules["player_low_hp_pct"]
        self._skills_at_last_level = dict(state.skills)
        self._daydream_eligible_at = now_mono + float(self._rules["radio_daydream_min_uptime_s"])
        self._current_place = state.location or state.cell
        if self._current_place:
            self._seen_places[self._current_place] = now_mono
        if state.in_combat:
            self._start_combat(state, now_mono)

    def _skill_label(self, key: str) -> str:
        entry = self._skills.get(key, {})
        return str(entry.get("label", key))

    def _check_player_health(
        self, state: SkyrimState, now_dt: datetime, events: list[GameEvent]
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
                    "summary": f"The Dragonborn is badly hurt at {state.hp_pct:.0f}% health.",
                    "hp_pct": round(state.hp_pct),
                    "ttl_s": 20,
                },
                timestamp=now_dt,
            )
        )

    def _start_combat(self, state: SkyrimState, now_mono: float) -> None:
        self._combat = _CombatTracker(
            active=True,
            last_tick_at=now_mono,
            was_paused=self.is_quiet_menu(state.menus),
            active_duration_s=0.0,
            start_hp_pct=state.hp_pct,
            min_hp_pct=state.hp_pct,
        )

    def _update_combat_samples(self, state: SkyrimState, now_mono: float) -> None:
        delta = max(0.0, now_mono - self._combat.last_tick_at)
        paused_now = self.is_quiet_menu(state.menus)
        if not self._combat.was_paused and not paused_now:
            self._combat.active_duration_s += delta
        self._combat.last_tick_at = now_mono
        self._combat.was_paused = paused_now
        self._combat.min_hp_pct = min(self._combat.min_hp_pct, state.hp_pct)

    def _check_combat(
        self, state: SkyrimState, now_mono: float, now_dt: datetime, events: list[GameEvent]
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

    def _finish_combat(self, state: SkyrimState, now_dt: datetime, events: list[GameEvent]) -> None:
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
        place = state.location or state.cell or "the wilds of Skyrim"
        facts = [
            f"Lowest Dragonborn health during the fight: {tracker.min_hp_pct:.0f}%.",
            f"Active combat lasted about {duration_s:.0f} seconds.",
            f"Location: {place}.",
        ]
        events.append(
            GameEvent(
                kind="hard_battle",
                priority="notable",
                data={
                    "summary": (
                        f"Survived a tough fight in {place} "
                        f"(lowest health {tracker.min_hp_pct:.0f}%)."
                    ),
                    "facts": facts,
                    "min_hp_pct": round(tracker.min_hp_pct),
                    "memory_salience": 0.65,
                    "ttl_s": 60,
                },
                timestamp=now_dt,
            )
        )

    def _check_level_up(
        self, state: SkyrimState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        if state.level <= self._prev.level:
            return
        risen = [
            f"{self._skill_label(key)} {self._skills_at_last_level.get(key, 0.0):.0f}→{value:.0f}"
            for key, value in state.skills.items()
            if value > self._skills_at_last_level.get(key, 0.0)
        ]
        facts: list[str] = []
        if risen:
            facts.append("Skills that rose since the last level: " + ", ".join(risen) + ".")
        facts.append(
            "Give brief, practical advice on 1-2 skills worth raising next based on these stats."
        )
        self._skills_at_last_level = dict(state.skills)
        events.append(
            GameEvent(
                kind="level_up",
                priority="notable",
                data={
                    "summary": f"The Dragonborn reached level {state.level}!",
                    "level": state.level,
                    "facts": facts,
                    "memory_salience": 0.7,
                    "ttl_s": 90,
                },
                timestamp=now_dt,
            )
        )

    def _check_skill_milestones(
        self, state: SkyrimState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        step = float(self._rules["skill_milestone_step"])
        if step <= 0:
            return
        for key, value in state.skills.items():
            prev_milestone = int(self._prev.skills.get(key, 0.0) // step)
            milestone = int(value // step)
            for crossed in range(prev_milestone + 1, milestone + 1):
                label = self._skill_label(key)
                events.append(
                    GameEvent(
                        kind="skill_milestone",
                        priority="ambient",
                        data={
                            "summary": f"{label} reached {crossed * int(step)}.",
                            "skill": label,
                            "milestone": crossed * int(step),
                            "ttl_s": 45,
                        },
                        timestamp=now_dt,
                    )
                )

    def _check_dragon_souls(
        self, state: SkyrimState, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        if state.dragon_souls <= self._prev.dragon_souls:
            return
        events.append(
            GameEvent(
                kind="dragon_soul",
                priority="notable",
                data={
                    "summary": (
                        f"The Dragonborn absorbed a dragon soul; now has {state.dragon_souls}."
                    ),
                    "dragon_souls": state.dragon_souls,
                    "memory_salience": 0.7,
                    "ttl_s": 75,
                },
                timestamp=now_dt,
            )
        )

    def _check_location(
        self, state: SkyrimState, now_mono: float, now_dt: datetime, events: list[GameEvent]
    ) -> bool:
        """Track settled places and report arrivals, including recent revisits."""
        place = state.location or state.cell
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
        if now_mono - last_seen < float(self._rules["arrival_repeat_s"]):
            return True
        events.append(
            GameEvent(
                kind="location_arrival",
                priority="ambient",
                data={
                    "summary": f"Arrived at {place}.",
                    "place": place,
                    "memory_salience": 0.5,
                    "memory_arrival": True,
                    "ttl_s": 45,
                },
                timestamp=now_dt,
            )
        )
        return True

    def _check_radio_daydream(
        self,
        state: SkyrimState,
        arrived: bool,
        now_mono: float,
        now_dt: datetime,
        events: list[GameEvent],
    ) -> None:
        if state.in_combat or now_mono < self._daydream_eligible_at:
            return
        place = state.location or state.cell
        if not place or place != self._current_place:
            return
        if not arrived and now_mono < self._daydream_check_at:
            return
        self._daydream_check_at = now_mono + float(self._rules["radio_daydream_cooldown_s"])
        if self._rng.random() >= float(self._rules["radio_daydream_chance"]):
            return
        self._daydream_eligible_at = self._daydream_check_at
        region = state.worldspace or "Skyrim"
        setting = f"{place} in {region}" if place != region else place
        events.append(
            GameEvent(
                kind="radio_daydream",
                priority="ambient",
                data={
                    "summary": (
                        f"An oldies radio station would be a great idea here at {setting}. "
                        "Wonder what Mr. New Vegas or Three Dog would make of this place."
                    ),
                    "speaker": "dj",
                    "place": place,
                    "region": region,
                },
                timestamp=now_dt,
            )
        )

    def _check_gold(
        self, state: SkyrimState, now_mono: float, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        gained = state.gold - self._prev.gold
        if gained < int(self._rules["big_gold_min"]):
            return
        if now_mono - self._last_big_gold_at < float(self._rules["big_gold_cooldown_s"]):
            return
        self._last_big_gold_at = now_mono
        events.append(
            GameEvent(
                kind="big_gold_gain",
                priority="ambient",
                data={
                    "summary": f"The Dragonborn gained {gained} gold (now {state.gold}).",
                    "gained": gained,
                    "gold": state.gold,
                    "ttl_s": 45,
                },
                timestamp=now_dt,
            )
        )

    def _book_teaches(self, teaches: str) -> str:
        if teaches.startswith("skill:"):
            return f"the {self._skill_label(teaches[len('skill:') :])} skill"
        if teaches.startswith("spell:"):
            return f"the spell {teaches[len('spell:') :]}"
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
        self, state: SkyrimState, now_mono: float, now_dt: datetime, events: list[GameEvent]
    ) -> None:
        assert self._prev is not None
        book = state.book
        if book is None:
            return
        prev_book = self._prev.book
        if prev_book is not None and prev_book.form_id == book.form_id:
            return
        if book.title in self._rules["book_skip_titles"]:
            return
        last_seen = self._seen_books.get(book.form_id, -math.inf)
        self._seen_books[book.form_id] = now_mono
        if now_mono - last_seen < float(self._rules["book_repeat_s"]):
            return
        events.append(self._book_event(book, now_dt))

    def _book_event(self, book: Book, now_dt: datetime) -> GameEvent:
        teaches = self._book_teaches(book.teaches)
        summary = f"The Dragonborn is reading '{book.title}'."
        if teaches:
            summary = f"The Dragonborn is reading '{book.title}', which teaches {teaches}."
        excerpt = self._book_excerpt(book.text)
        facts = [
            "Remark briefly on the book: its content, its reputation in Skyrim "
            "lore, or the skill it teaches. Do not read it aloud."
        ]
        if excerpt:
            facts.append(f"Opening text of the book: {excerpt}")
        return GameEvent(
            kind="book_opened",
            priority="notable",
            data={
                "summary": summary,
                "title": book.title,
                "teaches": teaches,
                "from_world": book.from_world,
                "excerpt": excerpt,
                "facts": facts,
                "ttl_s": 60,
            },
            timestamp=now_dt,
        )
