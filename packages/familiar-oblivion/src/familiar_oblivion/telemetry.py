"""Read Oblivion Remastered OBSE64 telemetry snapshots."""

import math
import os
import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from familiar.interfaces import load_data

SNAPSHOT_FORMAT_VERSION = 1
_BOOK_TAG_RE = re.compile(r"<[^>]*>")


@dataclass(frozen=True)
class Book:
    form_id: str
    title: str
    teaches: str
    from_world: bool
    text: str


def clean_book_text(text: str) -> str:
    """Strip book markup and collapse whitespace."""
    text = _BOOK_TAG_RE.sub(" ", text)
    return " ".join(text.replace("[pagebreak]", " ").split())


@dataclass(frozen=True)
class PersuasionEvent:
    seq: int
    npc: str
    delta: float
    disposition: int
    in_persuasion: bool


@dataclass
class OblivionState:
    connected: bool = False
    session_id: str = ""
    format_version: int = 0
    hp: float = 0.0
    max_hp: float = 0.0
    magicka: float = 0.0
    max_magicka: float = 0.0
    fatigue: float = 0.0
    max_fatigue: float = 0.0
    level: int = 1
    gold: int = 0
    in_combat: bool = False
    sneaking: bool = False
    in_interior: bool = False
    game_hour: float = 12.0
    fame: int = 0
    infamy: int = 0
    bounty: int = 0
    ready_to_level: bool = False
    in_se_world: bool = False
    over_encumbered: bool = False
    riding_horse: bool = False
    sleeping: bool = False
    menu_mode: int = 0
    menus: tuple[str, ...] = ()
    cell: str = ""
    worldspace: str = ""
    region: str = ""
    position: tuple[float, float, float] | None = None
    attributes: dict[str, float] = field(default_factory=dict)
    skills: dict[str, float] = field(default_factory=dict)
    days_passed: int = 0
    oblivion_gates_shut: int = 0
    quests_completed: int = 0
    murders: int = 0
    mtime: float = 0.0
    book: Book | None = None
    persuasion: PersuasionEvent | None = None

    @property
    def hp_pct(self) -> float:
        return _pct(self.hp, self.max_hp)

    @property
    def magicka_pct(self) -> float:
        return _pct(self.magicka, self.max_magicka)

    @property
    def fatigue_pct(self) -> float:
        return _pct(self.fatigue, self.max_fatigue)


def _pct(value: float, maximum: float) -> float:
    if maximum <= 0:
        return 0.0
    return max(0.0, min(100.0, value / maximum * 100.0))


def parse_snapshot(text: str, *, rules_data: dict | None = None) -> OblivionState | None:
    """Return a complete FORMAT|1 snapshot, ignoring unrecognized records."""
    lines = text.strip().splitlines()
    if not lines or lines[-1].strip() != "END":
        return None

    rules = rules_data if rules_data is not None else load_data("familiar_oblivion", "rules").value
    state = OblivionState()
    seen: set[str] = set()
    for line in lines[:-1]:
        tag, *values = line.strip().split("|")
        try:
            if _apply_record(state, tag, values, rules):
                seen.add(tag)
        except ValueError:
            return None

    if not {"FORMAT", "STATE"} <= seen or state.format_version != SNAPSHOT_FORMAT_VERSION:
        return None
    if state.connected and "PLAYER" not in seen:
        return None
    return state


def _finite(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"Non-finite telemetry value: {value}")
    return number


def _flag(value: str) -> bool:
    if value not in {"0", "1"}:
        raise ValueError(f"Invalid telemetry flag: {value}")
    return value == "1"


def _apply_player(state: OblivionState, values: list[str]) -> None:
    (
        hp,
        max_hp,
        magicka,
        max_magicka,
        fatigue,
        max_fatigue,
        level,
        gold,
        combat,
        sneaking,
        interior,
        hour,
        fame,
        infamy,
        bounty,
        ready,
        isles,
        encumbered,
        mounted,
        sleeping,
    ) = values
    state.hp, state.max_hp = _finite(hp), _finite(max_hp)
    state.magicka, state.max_magicka = _finite(magicka), _finite(max_magicka)
    state.fatigue, state.max_fatigue = _finite(fatigue), _finite(max_fatigue)
    state.level, state.gold = int(level), int(gold)
    state.in_combat, state.sneaking, state.in_interior = map(_flag, (combat, sneaking, interior))
    state.game_hour = _finite(hour)
    state.fame, state.infamy, state.bounty = map(int, (fame, infamy, bounty))
    state.ready_to_level, state.in_se_world, state.over_encumbered = map(
        _flag, (ready, isles, encumbered)
    )
    state.riding_horse, state.sleeping = _flag(mounted), _flag(sleeping)


def _apply_record(state: OblivionState, tag: str, values: list[str], rules: dict) -> bool:
    match tag, values:
        case "FORMAT", [version]:
            state.format_version = int(version)
        case "SESSION", [session_id]:
            state.session_id = session_id
        case "STATE", ["connected" | "disconnected" as status]:
            state.connected = status == "connected"
        case "PLAYER", [*fields] if len(fields) == 20:
            _apply_player(state, fields)
        case "MENUS", [mode, names]:
            state.menu_mode = int(mode)
            state.menus = tuple(name for name in names.split(";") if name)
        case "CELL", [name]:
            state.cell = name
        case "WORLD", [name]:
            state.worldspace = name
        case "REGION", [name]:
            state.region = name
        case "POS", [x, y, z]:
            state.position = (_finite(x), _finite(y), _finite(z))
        case "ATTRIBUTES", [*fields] if len(fields) == 8:
            state.attributes = dict(zip(rules["attribute_keys"], map(_finite, fields), strict=True))
        case "SKILLS", [*fields] if len(fields) == 21:
            state.skills = dict(zip(rules["skill_keys"], map(_finite, fields), strict=True))
        case "STATS", [days, gates, quests, murders]:
            state.days_passed, state.oblivion_gates_shut, state.quests_completed, state.murders = (
                map(int, (days, gates, quests, murders))
            )
        case "BOOK", [form_id, title, teaches, from_world]:
            state.book = Book(form_id, title, teaches, _flag(from_world), "")
        case "BOOKTEXT", [*parts] if parts and state.book is not None:
            state.book = replace(state.book, text=clean_book_text("|".join(parts)))
        case "PERSUASION", [seq, npc, delta, disposition, in_persuasion]:
            state.persuasion = PersuasionEvent(
                int(seq), npc, _finite(delta), int(disposition), _flag(in_persuasion)
            )
        case _:
            return False
    return True


class TelemetryReader:
    """Poll snapshots and keep the last valid state through partial writes."""

    def __init__(self, telemetry_file: Path | None, stale_after_s: float = 12.0) -> None:
        self.telemetry_file = telemetry_file
        self.stale_after_s = stale_after_s
        self._rules = load_data("familiar_oblivion", "rules").value
        self.state = OblivionState()
        self.last_valid = False

    def fresh(self, now: float | None = None) -> bool:
        if not self.state.connected or self.state.mtime <= 0:
            return False
        current = time.time() if now is None else now
        return current - self.state.mtime <= self.stale_after_s

    def poll_snapshot(self) -> OblivionState:
        self.last_valid = False
        if self.telemetry_file is None:
            return self.state
        try:
            with self.telemetry_file.open(encoding="utf-8", errors="replace") as snapshot:
                mtime = os.fstat(snapshot.fileno()).st_mtime
                text = snapshot.read()
        except FileNotFoundError:
            self.state = OblivionState()
            return self.state
        except OSError:
            return self.state

        parsed = parse_snapshot(text, rules_data=self._rules)
        if parsed is not None:
            parsed.mtime = mtime
            self.state = parsed
            self.last_valid = True
        return self.state
