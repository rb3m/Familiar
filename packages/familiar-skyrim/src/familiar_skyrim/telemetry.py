"""Telemetry snapshot reader for the Skyrim Special Edition SKSE plugin."""

import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from familiar.interfaces import load_data

SNAPSHOT_FORMAT_VERSION = 1

_BOOK_TAG_RE = re.compile(r"<[^>]*>")


@dataclass(frozen=True)
class Follower:
    name: str
    hp: float
    max_hp: float
    in_combat: bool
    dead: bool

    @property
    def hp_pct(self) -> float:
        return _pct(self.hp, self.max_hp)


def _pct(value: float, maximum: float) -> float:
    if maximum <= 0:
        return 0.0
    return max(0.0, min(100.0, (value / maximum) * 100.0))


@dataclass(frozen=True)
class Book:
    form_id: str
    title: str
    teaches: str
    from_world: bool
    text: str


def clean_book_text(text: str) -> str:
    """Strip game markup (<...> tags, [pagebreak]) and collapse whitespace."""
    text = _BOOK_TAG_RE.sub(" ", text)
    text = text.replace("[pagebreak]", " ")
    return " ".join(text.split())


@dataclass
class SkyrimState:
    connected: bool = False
    session_id: str = ""
    format_version: int = 0
    hp: float = 0.0
    max_hp: float = 0.0
    magicka: float = 0.0
    max_magicka: float = 0.0
    stamina: float = 0.0
    max_stamina: float = 0.0
    level: int = 1
    gold: int = 0
    in_combat: bool = False
    sneaking: bool = False
    in_interior: bool = False
    game_hour: float = 12.0
    dragon_souls: int = 0
    menus: tuple[str, ...] = ()
    cell: str = ""
    worldspace: str = ""
    location: str = ""
    position: tuple[float, float, float] | None = None
    skills: dict[str, float] = field(default_factory=dict)
    followers: tuple[Follower, ...] = ()
    book: Book | None = None
    mtime: float = 0.0

    @property
    def hp_pct(self) -> float:
        return _pct(self.hp, self.max_hp)

    @property
    def magicka_pct(self) -> float:
        return _pct(self.magicka, self.max_magicka)

    @property
    def stamina_pct(self) -> float:
        return _pct(self.stamina, self.max_stamina)


def _float(value: str, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed):
        return default
    return parsed


def _int(value: str, default: int = 0) -> int:
    return int(round(_float(value, float(default))))


def parse_snapshot(text: str, *, rules_data: dict | None = None) -> SkyrimState | None:
    """Parse a complete pipe-delimited snapshot; return None if incomplete/mid-write."""
    rules_cfg = (
        rules_data if rules_data is not None else load_data("familiar_skyrim", "rules").value
    )
    state = SkyrimState()
    followers: list[Follower] = []
    book_fields: dict[str, str] = {}
    seen_tags: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("|")
        if _apply_line(parts, state, followers, book_fields, rules_cfg):
            seen_tags.add(parts[0])
    if "STATE" not in seen_tags or "END" not in seen_tags:
        return None
    if "FORMAT" not in seen_tags or state.format_version != SNAPSHOT_FORMAT_VERSION:
        return None
    if state.connected and "PLAYER" not in seen_tags:
        return None
    state.followers = tuple(followers)
    if "form_id" in book_fields:
        state.book = Book(
            form_id=book_fields["form_id"],
            title=book_fields.get("title", ""),
            teaches=book_fields.get("teaches", ""),
            from_world=book_fields.get("from_world") == "1",
            text=clean_book_text(book_fields.get("text", "")),
        )
    return state


def _apply_line(
    parts: list[str],
    state: SkyrimState,
    followers: list[Follower],
    book_fields: dict[str, str],
    rules_cfg: dict,
) -> bool:
    tag = parts[0]
    match tag:
        case "END":
            return True
        case "FORMAT" if len(parts) >= 2:
            state.format_version = _int(parts[1], -1)
            return True
        case "SESSION" if len(parts) >= 2:
            state.session_id = parts[1]
            return True
        case "STATE" if len(parts) >= 2:
            state.connected = parts[1].lower() == "connected"
            return True
        case "PLAYER" if len(parts) >= 14:
            state.hp = _float(parts[1])
            state.max_hp = _float(parts[2])
            state.magicka = _float(parts[3])
            state.max_magicka = _float(parts[4])
            state.stamina = _float(parts[5])
            state.max_stamina = _float(parts[6])
            state.level = _int(parts[7], 1)
            state.gold = _int(parts[8])
            state.in_combat = _int(parts[9]) != 0
            state.sneaking = _int(parts[10]) != 0
            state.in_interior = _int(parts[11]) != 0
            state.game_hour = _float(parts[12], 12.0)
            state.dragon_souls = _int(parts[13])
            return True
        case "MENUS" if len(parts) >= 2:
            value = "|".join(parts[1:]).strip()
            state.menus = tuple(name for name in value.split(";") if name) if value else ()
            return True
        case "CELL" if len(parts) >= 2:
            state.cell = "|".join(parts[1:])
            return True
        case "WORLD" if len(parts) >= 2:
            state.worldspace = "|".join(parts[1:])
            return True
        case "LOCATION" if len(parts) >= 2:
            state.location = "|".join(parts[1:])
            return True
        case "POS" if len(parts) == 4:
            x, y, z = (_float(value, math.nan) for value in parts[1:])
            if all(map(math.isfinite, (x, y, z))):
                state.position = (x, y, z)
            return True
        case "SKILLS" if len(parts) >= 19:
            keys = rules_cfg["skill_keys"]
            state.skills = {key: _float(parts[idx + 1]) for idx, key in enumerate(keys)}
            return True
        case "BOOK" if len(parts) >= 5:
            book_fields["form_id"] = parts[1]
            book_fields["title"] = parts[2]
            book_fields["teaches"] = parts[3]
            book_fields["from_world"] = parts[4]
            return True
        case "BOOKTEXT" if len(parts) >= 2:
            # BOOKTEXT without a preceding BOOK record is ignored.
            if "form_id" in book_fields:
                book_fields["text"] = "|".join(parts[1:])
            return True
        case "FOLLOWER" if len(parts) >= 6:
            followers.append(
                Follower(
                    name=parts[1],
                    hp=_float(parts[2]),
                    max_hp=_float(parts[3]),
                    in_combat=_int(parts[4]) != 0,
                    dead=_int(parts[5]) != 0,
                )
            )
            return True
    return False


class TelemetryReader:
    """Reads complete atomically-replaced telemetry snapshots from the SKSE plugin."""

    def __init__(self, telemetry_file: Path | None, stale_after_s: float = 12.0) -> None:
        self.telemetry_file = telemetry_file
        self.stale_after_s = stale_after_s
        self._rules_cfg = load_data("familiar_skyrim", "rules").value
        self.state = SkyrimState()
        self.last_valid = False

    def fresh(self, now: float | None = None) -> bool:
        if not self.state.connected or self.state.mtime <= 0:
            return False
        current = time.time() if now is None else now
        return (current - self.state.mtime) <= self.stale_after_s

    def poll_snapshot(self) -> SkyrimState:
        if not self.telemetry_file or not self.telemetry_file.is_file():
            self.state = SkyrimState()
            self.last_valid = False
            return self.state
        try:
            stat = self.telemetry_file.stat()
            text = self.telemetry_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            self.last_valid = False
            return self.state
        parsed = parse_snapshot(text, rules_data=self._rules_cfg)
        if parsed is None:
            # Partial/mid-write frame: retain previous valid state.
            self.last_valid = False
            return self.state
        parsed.mtime = stat.st_mtime
        self.state = parsed
        self.last_valid = True
        return parsed
