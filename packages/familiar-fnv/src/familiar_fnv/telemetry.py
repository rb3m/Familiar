"""Telemetry snapshot and item-event reader for Fallout: New Vegas."""

import math
import time
from dataclasses import dataclass, field
from pathlib import Path

from familiar.interfaces import load_data


@dataclass(frozen=True)
class PartyMember:
    name: str
    hp: float
    max_hp: float
    in_combat: bool
    dead: bool

    @property
    def hp_pct(self) -> float:
        if self.max_hp <= 0:
            return 0.0
        return max(0.0, min(100.0, (self.hp / self.max_hp) * 100.0))


@dataclass(frozen=True)
class FactionStanding:
    name: str
    fame_pct: float
    infamy_pct: float
    fame_tier: int
    infamy_tier: int
    label: str
    stance: str


@dataclass(frozen=True)
class ItemPickup:
    name: str
    value: int
    item_type: str


@dataclass(frozen=True)
class MapMarker:
    name: str
    visible: int
    x: float
    y: float
    type_id: int

    @property
    def key(self) -> tuple[float, float, int]:
        return self.x, self.y, self.type_id


@dataclass
class FnvState:
    connected: bool = False
    session_id: str = ""
    hp: float = 0.0
    max_hp: float = 0.0
    level: int = 1
    rads: float = 0.0
    carry_weight: float = 0.0
    max_carry_weight: float = 0.0
    karma: float = 0.0
    caps: int = 0
    in_combat: bool = False
    sneaking: bool = False
    menu_mode: int = 0
    in_interior: bool = False
    game_hour: float = 12.0
    quests_completed: int = 0
    kills: int = 0
    hardcore: bool = False
    cell: str = ""
    worldspace: str = ""
    active_quest: str = ""
    weapon: str = ""
    radio: str = ""
    crosshair: str = ""
    special: dict[str, int] = field(default_factory=dict)
    skills: dict[str, int] = field(default_factory=dict)
    party: tuple[PartyMember, ...] = ()
    factions: tuple[FactionStanding, ...] = ()
    mtime: float = 0.0
    acquired_monotonic: float = 0.0
    position: tuple[float, float, float] | None = None
    locations_discovered: int | None = None
    world_id: str = ""
    markers: tuple[MapMarker, ...] = ()
    markers_loaded: bool = False

    @property
    def hp_pct(self) -> float:
        if self.max_hp <= 0:
            return 0.0
        return max(0.0, min(100.0, (self.hp / self.max_hp) * 100.0))

    @property
    def carry_pct(self) -> float:
        if self.max_carry_weight <= 0:
            return 0.0
        return max(0.0, min(100.0, (self.carry_weight / self.max_carry_weight) * 100.0))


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


def _pct_to_tier(pct: float, thresholds: list[float]) -> int:
    tier = 0
    for cutoff in thresholds:
        if pct >= cutoff:
            tier += 1
    return min(3, tier)


def _resolve_tier(
    fame_pct: float, infamy_pct: float, factions_data: dict
) -> tuple[int, int, str, str]:
    thresholds = factions_data["pct_thresholds"]
    fame_tier = _pct_to_tier(fame_pct, thresholds)
    infamy_tier = _pct_to_tier(infamy_pct, thresholds)
    entry = factions_data["tiers"].get(
        f"{fame_tier}:{infamy_tier}", {"label": "Neutral", "stance": "neutral"}
    )
    return fame_tier, infamy_tier, str(entry["label"]), str(entry["stance"])


def parse_snapshot(
    text: str,
    *,
    factions_data: dict | None = None,
    rules_data: dict | None = None,
) -> FnvState | None:
    """Parse a complete pipe-delimited snapshot; return None if incomplete/mid-write."""
    factions_cfg = (
        factions_data if factions_data is not None else load_data("familiar_fnv", "factions").value
    )
    rules_cfg = rules_data if rules_data is not None else load_data("familiar_fnv", "rules").value
    state = FnvState()
    party: list[PartyMember] = []
    factions: list[FactionStanding] = []
    seen_tags: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("|")
        if _apply_line(parts, state, party, factions, factions_cfg, rules_cfg):
            seen_tags.add(parts[0])
    if "STATE" not in seen_tags or "END" not in seen_tags:
        return None
    if state.connected and "PLAYER" not in seen_tags:
        return None
    state.party = tuple(party)
    state.factions = tuple(factions)
    return state


def _apply_line(
    parts: list[str],
    state: FnvState,
    party: list[PartyMember],
    factions: list[FactionStanding],
    factions_cfg: dict,
    rules_cfg: dict,
) -> bool:
    tag = parts[0]
    match tag:
        case "END":
            return True
        case "STATE" if len(parts) >= 2:
            state.connected = parts[1].lower() == "connected"
            return True
        case "SESSION" if len(parts) >= 2:
            state.session_id = parts[1]
            return True
        case "PLAYER" if len(parts) >= 17:
            state.hp = _float(parts[1])
            state.max_hp = _float(parts[2])
            state.level = _int(parts[3], 1)
            state.rads = _float(parts[4])
            state.carry_weight = _float(parts[5])
            state.max_carry_weight = _float(parts[6])
            state.karma = _float(parts[7])
            state.caps = _int(parts[8])
            state.in_combat = _int(parts[9]) != 0
            state.sneaking = _int(parts[10]) != 0
            state.menu_mode = _int(parts[11])
            state.in_interior = _int(parts[12]) != 0
            state.game_hour = _float(parts[13], 12.0)
            state.quests_completed = _int(parts[14])
            state.kills = _int(parts[15])
            state.hardcore = _int(parts[16]) != 0
            return True
        case "CELL" if len(parts) >= 2:
            state.cell = parts[1]
            return True
        case "WORLD" if len(parts) >= 2:
            state.worldspace = "|".join(parts[1:])
            return True
        case "WORLD_ID" if len(parts) == 2:
            state.world_id = parts[1]
            return True
        case "POS" if len(parts) == 4:
            x, y, z = (_float(value, math.nan) for value in parts[1:])
            if all(map(math.isfinite, (x, y, z))):
                state.position = (x, y, z)
            return True
        case "LOCS" if len(parts) == 2:
            count = _int(parts[1], -1)
            state.locations_discovered = count if count >= 0 else None
            return True
        case "QUEST" if len(parts) >= 2:
            state.active_quest = parts[1]
            return True
        case "WEAPON" if len(parts) >= 2:
            state.weapon = parts[1]
            return True
        case "RADIO" if len(parts) >= 2:
            state.radio = parts[1]
            return True
        case "CROSSHAIR" if len(parts) >= 2:
            state.crosshair = parts[1]
            return True
        case "SPECIAL" if len(parts) >= 8:
            names = rules_cfg["special_names"]
            state.special = {name: _int(parts[idx + 1]) for idx, name in enumerate(names)}
            return True
        case "SKILLS" if len(parts) >= 14:
            keys = rules_cfg["skill_keys"]
            state.skills = {key: _int(parts[idx + 1]) for idx, key in enumerate(keys)}
            return True
        case "PARTY" if len(parts) >= 6:
            party.append(
                PartyMember(
                    name=parts[1],
                    hp=_float(parts[2]),
                    max_hp=_float(parts[3]),
                    in_combat=_int(parts[4]) != 0,
                    dead=_int(parts[5]) != 0,
                )
            )
            return True
        case "FACTION" if len(parts) >= 4:
            fame_pct = _float(parts[2])
            infamy_pct = _float(parts[3])
            f_tier, i_tier, label, stance = _resolve_tier(fame_pct, infamy_pct, factions_cfg)
            factions.append(
                FactionStanding(
                    name=parts[1],
                    fame_pct=fame_pct,
                    infamy_pct=infamy_pct,
                    fame_tier=f_tier,
                    infamy_tier=i_tier,
                    label=label,
                    stance=stance,
                )
            )
            return True
    return False


@dataclass(frozen=True)
class _MarkerSnapshot:
    worldspace: str
    world_id: str
    session_id: str
    locations_discovered: int
    markers: tuple[MapMarker, ...]

    def matches(self, state: FnvState) -> bool:
        return (
            self.worldspace == state.worldspace
            and self.world_id == state.world_id
            and self.session_id == state.session_id
            and self.locations_discovered == state.locations_discovered
        )


def _parse_marker(line: str) -> MapMarker | None:
    fields = line.removeprefix("MARKER|").rsplit("|", 4)
    if len(fields) != 5:
        return None
    name, vis, raw_x, raw_y, kind = fields
    visible = _int(vis, -1)
    x = _float(raw_x, math.nan)
    y = _float(raw_y, math.nan)
    if visible < 0 or not math.isfinite(x) or not math.isfinite(y):
        return None
    # Visibility and position are sufficient to track hidden markers without their names.
    return MapMarker(name if visible >= 1 else "", visible, x, y, _int(kind, -1))


def _parse_markers(text: str) -> _MarkerSnapshot | None:
    lines = text.splitlines()
    if not lines or lines[-1] != "END":
        return None
    headers: dict[str, str] = {}
    markers: list[MapMarker] = []
    for line in lines[:-1]:
        tag, _, value = line.partition("|")
        if tag in {"WORLD", "WORLD_ID", "SESSION", "LOCS"}:
            headers[tag] = value
        if tag != "MARKER":
            continue
        marker = _parse_marker(line)
        if marker is not None:
            markers.append(marker)
    count = _int(headers.get("LOCS", ""), -1)
    if count < 0 or not all(headers.get(tag) for tag in ("WORLD", "WORLD_ID", "SESSION")):
        return None
    return _MarkerSnapshot(
        headers["WORLD"], headers["WORLD_ID"], headers["SESSION"], count, tuple(markers)
    )


class TelemetryReader:
    """Reads complete JIP Script Runner snapshots and safely tails item pickups."""

    def __init__(
        self,
        telemetry_file: Path | None,
        events_file: Path | None,
        stale_after_s: float = 12.0,
        *,
        markers_file: Path | None = None,
    ) -> None:
        self.telemetry_file = telemetry_file
        self.events_file = events_file
        self.stale_after_s = stale_after_s
        self.markers_file = markers_file
        self._marker_signature: tuple[int, int, int, int] | None = None
        self._marker_snapshot: _MarkerSnapshot | None = None
        self._factions_cfg = load_data("familiar_fnv", "factions").value
        self._rules_cfg = load_data("familiar_fnv", "rules").value
        self._events_identity: tuple[int, int] | None = None
        self._events_offset = self._initial_events_offset()
        self.state = FnvState()
        self.last_valid = False

    def _initial_events_offset(self) -> int:
        if not self.events_file or not self.events_file.is_file():
            return 0
        try:
            stat = self.events_file.stat()
            self._events_identity = (stat.st_dev, stat.st_ino)
            return stat.st_size
        except OSError:
            return 0

    def fresh(self, now: float | None = None) -> bool:
        if not self.state.connected or self.state.mtime <= 0:
            return False
        current = time.time() if now is None else now
        return (current - self.state.mtime) <= self.stale_after_s

    def poll_snapshot(self) -> FnvState:
        if not self.telemetry_file or not self.telemetry_file.is_file():
            self.state = FnvState()
            self.last_valid = False
            return self.state
        try:
            stat = self.telemetry_file.stat()
            text = self.telemetry_file.read_text(encoding="cp1252", errors="replace")
        except OSError:
            self.last_valid = False
            return self.state
        parsed = parse_snapshot(text, factions_data=self._factions_cfg, rules_data=self._rules_cfg)
        if parsed is None:
            # Partial/mid-write frame: retain previous valid state.
            self.last_valid = False
            return self.state
        parsed.mtime = stat.st_mtime
        parsed.acquired_monotonic = time.monotonic()
        self._attach_markers(parsed)
        self.state = parsed
        self.last_valid = True
        return parsed

    def _attach_markers(self, state: FnvState) -> None:
        path = self.markers_file
        if path is None or not state.connected or not state.world_id:
            return
        try:
            stat = path.stat()
            signature = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
            if signature != self._marker_signature:
                self._marker_snapshot = _parse_markers(
                    path.read_text(encoding="cp1252", errors="replace")
                )
                self._marker_signature = signature
        except OSError:
            return
        snapshot = self._marker_snapshot
        if snapshot is not None and snapshot.matches(state):
            state.markers = snapshot.markers
            state.markers_loaded = True

    def poll_pickups(self) -> list[ItemPickup]:
        if not self.events_file or not self.events_file.is_file():
            return []
        try:
            stat = self.events_file.stat()
            identity = (stat.st_dev, stat.st_ino)
            if identity != self._events_identity or stat.st_size < self._events_offset:
                self._events_identity = identity
                self._events_offset = 0
            if stat.st_size == self._events_offset:
                return []
            with self.events_file.open("rb") as handle:
                handle.seek(self._events_offset)
                chunk = handle.read()
        except OSError:
            return []
        # Commit offset only through the last complete newline-terminated line.
        last_nl = chunk.rfind(b"\n")
        if last_nl < 0:
            return []
        complete = chunk[: last_nl + 1]
        self._events_offset += len(complete)
        item_types = self._rules_cfg["item_types"]
        return _parse_pickups(complete.decode("cp1252", errors="replace"), item_types)


def _parse_pickups(text: str, item_types: dict | None = None) -> list[ItemPickup]:
    types_map = (
        item_types
        if item_types is not None
        else load_data("familiar_fnv", "rules").value["item_types"]
    )
    pickups: list[ItemPickup] = []
    for raw_line in text.splitlines():
        parts = raw_line.strip().split("|")
        if len(parts) < 4 or parts[0] != "PICKUP":
            continue
        type_id = _int(parts[3], -1)
        label = types_map.get(type_id) or types_map.get(str(type_id)) or "item"
        pickups.append(ItemPickup(name=parts[1], value=_int(parts[2]), item_type=str(label)))
    return pickups
