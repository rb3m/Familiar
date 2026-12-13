"""Overworld marker correlation and spoiler-free location formatting."""

import math
from dataclasses import dataclass

from familiar.interfaces import load_data

from .telemetry import FnvState, MapMarker

_COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
_DIRECTION_NAMES = (
    "north",
    "northeast",
    "east",
    "southeast",
    "south",
    "southwest",
    "west",
    "northwest",
)


def compass_bearing(dx: float, dy: float) -> str:
    degrees = math.degrees(math.atan2(dx, dy))
    return _COMPASS[math.floor((degrees + 22.5) / 45) % len(_COMPASS)]


def region_name(state: FnvState) -> str:
    return state.worldspace or "Mojave Wasteland"


def cell_location_available(state: FnvState) -> bool:
    return state.in_interior or (
        state.position is None and not state.world_id and state.locations_discovered is None
    )


@dataclass(frozen=True)
class MarkerDistance:
    marker: MapMarker
    distance_m: float
    direction: str

    @property
    def named(self) -> bool:
        return self.marker.visible >= 1 and bool(self.marker.name)

    @property
    def direction_name(self) -> str:
        return _DIRECTION_NAMES[_COMPASS.index(self.direction)]

    def hint(self) -> str:
        name = self.marker.name if self.named else "an undiscovered location"
        return f"{name} about {self.distance_m:.0f} m {self.direction_name}"


class MarkerMap:
    def __init__(self) -> None:
        self._settings = load_data("familiar_fnv", "markers").value
        self.nearby_radius_m = float(self._settings["nearby_radius_m"])
        self.whereabouts_radius_m = float(self._settings["whereabouts_radius_m"])
        self.arrival_radius_m = float(self._settings["arrival_radius_m"])
        self.cooldown_s = float(self._settings["marker_cooldown_s"])
        self.units_per_meter = float(self._settings["units_per_meter"])

    def measure(self, position: tuple[float, float, float], marker: MapMarker) -> MarkerDistance:
        dx = marker.x - position[0]
        dy = marker.y - position[1]
        return MarkerDistance(
            marker, math.hypot(dx, dy) / self.units_per_meter, compass_bearing(dx, dy)
        )

    def nearby(self, state: FnvState, radius_m: float) -> list[MarkerDistance]:
        position = state.position
        if position is None or state.in_interior:
            return []
        measured = (self.measure(position, marker) for marker in state.markers)
        return sorted(
            (item for item in measured if item.distance_m <= radius_m),
            key=lambda item: item.distance_m,
        )

    def place(self, state: FnvState) -> str:
        if cell_location_available(state):
            return state.cell or state.worldspace
        nearest = next(
            (
                item
                for item in self.nearby(state, self.whereabouts_radius_m)
                if item.named and item.marker.visible >= 2
            ),
            None,
        )
        return nearest.marker.name if nearest else state.worldspace

    def describe(self, state: FnvState) -> str:
        if cell_location_available(state):
            return f"{state.cell} ({region_name(state)})" if state.cell else region_name(state)
        nearby = self.nearby(state, self.nearby_radius_m)
        nearest = next((item for item in nearby if item.named), None)
        other = next(
            (
                item
                for item in nearby
                if item is not nearest and (item.named or not item.marker.visible)
            ),
            None,
        )
        location = self._relative_location(state, nearest)
        return f"{location}. Nearby is {other.hint()}" if other else location

    def _relative_location(self, state: FnvState, nearest: MarkerDistance | None) -> str:
        if nearest is None:
            return region_name(state)
        name = nearest.marker.name
        if round(nearest.distance_m) == 0:
            return f"At {name} ({region_name(state)})"
        opposite = _COMPASS[(_COMPASS.index(nearest.direction) + 4) % len(_COMPASS)]
        direction = _DIRECTION_NAMES[_COMPASS.index(opposite)]
        return f"~{nearest.distance_m:.0f} m {direction} of {name} ({region_name(state)})"

    def query(self, state: FnvState) -> dict:
        nearby = self.nearby(state, self.nearby_radius_m)
        named = [self._tool_place(item) for item in nearby if item.named]
        hints = [
            {"distance_m": round(item.distance_m), "direction": item.direction}
            for item in nearby
            if item.marker.visible == 0
        ]
        available = state.markers_loaded and not state.in_interior and state.position is not None
        return {
            "status": "done" if available else "unavailable",
            "detail": (
                f"Showing landmarks within {self.nearby_radius_m:g} m."
                if available
                else "Nearby map markers are available with outdoor telemetry."
            ),
            "places": named,
            "undiscovered": hints,
        }

    def _tool_place(self, item: MarkerDistance) -> dict:
        types = self._settings["marker_types"]
        type_id = item.marker.type_id
        return {
            "name": item.marker.name,
            "category": types.get(type_id) or types.get(str(type_id)) or "landmark",
            "distance_m": round(item.distance_m),
            "direction": item.direction,
        }
