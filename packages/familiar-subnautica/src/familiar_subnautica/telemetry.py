"""Telemetry snapshot reader for the Subnautica BepInEx plugin."""

import math
import time
from dataclasses import dataclass, field
from pathlib import Path

SNAPSHOT_FORMAT_VERSION = 1


def _pct(value: float, maximum: float) -> float:
    if maximum <= 0:
        return 0.0
    return max(0.0, min(100.0, (value / maximum) * 100.0))


def _float(value: str, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _int(value: str, default: int = 0) -> int:
    return int(round(_float(value, float(default))))


def _flag(value: str) -> bool:
    return _int(value) != 0


@dataclass(frozen=True)
class EquipmentState:
    foots: str = "None"
    head: str = "None"
    body: str = "None"
    gloves: str = "None"
    tank: str = "None"


@dataclass(frozen=True)
class VehicleState:
    kind: str
    name: str
    hp: float
    max_hp: float
    power: float
    max_power: float
    depth_m: float
    crush_depth_m: float
    docked: bool

    @property
    def hp_pct(self) -> float:
        return _pct(self.hp, self.max_hp)

    @property
    def power_pct(self) -> float:
        return _pct(self.power, self.max_power)


@dataclass(frozen=True)
class CyclopsState:
    speed_mode: str
    silent: bool
    noise: float
    fires: int
    leaks: int
    fire_suppression: bool
    shield: bool
    sonar: bool
    engine_on: bool
    crush_depth_m: float = 0.0


@dataclass(frozen=True)
class BaseState:
    inside: bool = False
    is_cyclops: bool = False
    is_base: bool = False
    power: float = 0.0
    max_power: float = 0.0
    hull_integrity: float = 0.0
    leaking: bool = False


@dataclass(frozen=True)
class QuietState:
    paused: bool = False
    pda_open: bool = False
    subtitles_queued: bool = False
    voice_playing: bool = False

    @property
    def quiet(self) -> bool:
        """True when nothing in the game is competing for the player's attention."""
        return not (self.paused or self.pda_open or self.subtitles_queued or self.voice_playing)


@dataclass(frozen=True)
class SubnauticaEvent:
    seq: int
    timestamp: str
    kind: str
    fields: tuple[str, ...] = ()


@dataclass
class SubnauticaState:
    connected: bool = False
    session_id: str = ""
    session_start: str = ""
    game_mode: str = ""
    format_version: int = 0
    hp: float = 0.0
    max_hp: float = 0.0
    o2: float = 0.0
    max_o2: float = 0.0
    food: float = 0.0
    water: float = 0.0
    depth_m: float = 0.0
    biome: str = ""
    underwater: bool = False
    motor_mode: str = ""
    radiation: float = 0.0
    infected: bool = False
    temp_c: float = 0.0
    day: int = 0
    day_fraction: float = 0.0
    position: tuple[float, float, float] | None = None
    equipment: EquipmentState = field(default_factory=EquipmentState)
    vehicle: VehicleState | None = None
    cyclops: CyclopsState | None = None
    base: BaseState = field(default_factory=BaseState)
    quiet: QuietState = field(default_factory=QuietState)
    events: tuple[SubnauticaEvent, ...] = ()
    mtime: float = 0.0

    @property
    def hp_pct(self) -> float:
        return _pct(self.hp, self.max_hp)

    @property
    def o2_pct(self) -> float:
        return _pct(self.o2, self.max_o2)


def parse_snapshot(text: str) -> SubnauticaState | None:
    """Parse a complete pipe-delimited snapshot; return None if incomplete/mid-write."""
    state = SubnauticaState()
    events: list[SubnauticaEvent] = []
    seen_tags: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("|")
        if _apply_line(parts, state, events):
            seen_tags.add(parts[0])
    required = {"FORMAT", "SESSION", "PLAYER", "END"}
    if not required <= seen_tags or state.format_version != SNAPSHOT_FORMAT_VERSION:
        return None
    if state.game_mode == "None":
        state.game_mode = "Survival"
    state.events = tuple(events)
    state.connected = True
    return state


def _apply_line(parts: list[str], state: SubnauticaState, events: list[SubnauticaEvent]) -> bool:
    tag = parts[0]
    match tag:
        case "END":
            return True
        case "FORMAT" if len(parts) >= 2:
            state.format_version = _int(parts[1], -1)
        case "SESSION" if len(parts) >= 4:
            state.session_id, state.session_start, state.game_mode = parts[1:4]
        case "PLAYER" if len(parts) >= 16:
            _apply_player(parts, state)
        case "POS" if len(parts) == 4:
            x, y, z = (_float(value, math.nan) for value in parts[1:])
            if all(map(math.isfinite, (x, y, z))):
                state.position = (x, y, z)
        case "EQUIP" if len(parts) >= 6:
            state.equipment = EquipmentState(*parts[1:6])
        case "VEHICLE":
            state.vehicle = _parse_vehicle(parts)
        case "CYCLOPS" if len(parts) >= 10:
            state.cyclops = CyclopsState(
                speed_mode=parts[1],
                silent=_flag(parts[2]),
                noise=_float(parts[3]),
                fires=_int(parts[4]),
                leaks=_int(parts[5]),
                fire_suppression=_flag(parts[6]),
                shield=_flag(parts[7]),
                sonar=_flag(parts[8]),
                engine_on=_flag(parts[9]),
                crush_depth_m=_float(parts[10]) if len(parts) >= 11 else 0.0,
            )
        case "BASE" if len(parts) >= 8:
            state.base = BaseState(
                inside=_flag(parts[1]),
                is_cyclops=_flag(parts[2]),
                is_base=_flag(parts[3]),
                power=_float(parts[4]),
                max_power=_float(parts[5]),
                hull_integrity=_float(parts[6]),
                leaking=_flag(parts[7]),
            )
        case "QUIET" if len(parts) >= 5:
            state.quiet = QuietState(*(_flag(value) for value in parts[1:5]))
        case "EVENT" if len(parts) >= 4:
            events.append(
                SubnauticaEvent(
                    seq=_int(parts[1]),
                    timestamp=parts[2],
                    kind=parts[3],
                    fields=tuple(parts[4:]),
                )
            )
        case _:
            return False
    return True


def _apply_player(parts: list[str], state: SubnauticaState) -> None:
    state.hp = _float(parts[1])
    state.max_hp = _float(parts[2])
    state.o2 = _float(parts[3])
    state.max_o2 = _float(parts[4])
    state.food = _float(parts[5])
    state.water = _float(parts[6])
    state.depth_m = _float(parts[7])
    state.biome = parts[8]
    state.underwater = _flag(parts[9])
    state.motor_mode = parts[10]
    state.radiation = _float(parts[11])
    state.infected = _flag(parts[12])
    state.temp_c = _float(parts[13])
    state.day = _int(parts[14])
    state.day_fraction = _float(parts[15])


def _parse_vehicle(parts: list[str]) -> VehicleState | None:
    if len(parts) < 10 or parts[1] == "none":
        return None
    return VehicleState(
        kind=parts[1],
        name=parts[2],
        hp=_float(parts[3]),
        max_hp=_float(parts[4]),
        power=_float(parts[5]),
        max_power=_float(parts[6]),
        depth_m=_float(parts[7]),
        crush_depth_m=_float(parts[8]),
        docked=_flag(parts[9]),
    )


class TelemetryReader:
    """Reads complete atomically-replaced snapshots and tracks the event ring per session."""

    def __init__(self, telemetry_file: Path | None, stale_after_s: float = 12.0) -> None:
        self.telemetry_file = telemetry_file
        self.stale_after_s = stale_after_s
        self.state = SubnauticaState()
        self.last_valid = False
        self.session_id = ""
        self.last_seq = 0
        self.new_events: tuple[SubnauticaEvent, ...] = ()
        self.ring_gap = False

    def fresh(self, now: float | None = None) -> bool:
        if not self.state.connected or self.state.mtime <= 0:
            return False
        current = time.time() if now is None else now
        return (current - self.state.mtime) <= self.stale_after_s

    def poll_snapshot(self) -> SubnauticaState:
        self.new_events = ()
        self.ring_gap = False
        if not self.telemetry_file or not self.telemetry_file.is_file():
            self.state = SubnauticaState()
            self.last_valid = False
            return self.state
        try:
            stat = self.telemetry_file.stat()
            text = self.telemetry_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            self.last_valid = False
            return self.state
        parsed = parse_snapshot(text)
        if parsed is None:
            # Partial/mid-write frame: retain previous valid state.
            self.last_valid = False
            return self.state
        parsed.mtime = stat.st_mtime
        self._track_events(parsed)
        self.state = parsed
        self.last_valid = True
        return parsed

    def _track_events(self, parsed: SubnauticaState) -> None:
        if parsed.session_id != self.session_id:
            self.session_id = parsed.session_id
            self.last_seq = 0
        fresh_events = tuple(event for event in parsed.events if event.seq > self.last_seq)
        if fresh_events:
            # A hole means the 64-event ring wrapped between two polls.
            self.ring_gap = self.last_seq > 0 and fresh_events[0].seq > self.last_seq + 1
            self.last_seq = fresh_events[-1].seq
        self.new_events = fresh_events
