"""Keep stations within a corridor of the route and assign mile markers."""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from stations.services.constants import CORRIDOR_MILES
from stations.services.routing import Route
from stations.services.station_source import StationPoint, load_stations

logger = logging.getLogger(__name__)

EARTH_RADIUS_MILES = 3958.7613
MILES_PER_LAT_DEGREE = 69.0
CELL_DEGREES = 0.05


@dataclass(frozen=True)
class CandidateStation:
    opis_id: str
    name: str
    address: str
    city: str
    state: str
    lat: float
    lon: float
    price: float
    mile_marker: float
    distance_to_route_miles: float


def _cumulative_miles(lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    """Haversine distance at every route vertex, starting at zero."""
    phi = np.radians(lats)
    lam = np.radians(lons)
    dphi = np.diff(phi)
    dlam = np.diff(lam)
    a = (
        np.sin(dphi / 2) ** 2
        + np.cos(phi[:-1]) * np.cos(phi[1:]) * np.sin(dlam / 2) ** 2
    )
    segment = 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))
    return np.concatenate(([0.0], np.cumsum(segment)))


def _cell(lat: float, lon: float) -> tuple[int, int]:
    return int(math.floor(lat / CELL_DEGREES)), int(
        math.floor(lon / CELL_DEGREES)
    )


def _segment_grid(
    lats: np.ndarray, lons: np.ndarray
) -> dict[tuple[int, int], list[int]]:
    """Index route segments by the grid cells their bounding box touches."""
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for index in range(len(lats) - 1):
        min_lat = min(lats[index], lats[index + 1])
        max_lat = max(lats[index], lats[index + 1])
        min_lon = min(lons[index], lons[index + 1])
        max_lon = max(lons[index], lons[index + 1])

        lat_start, lon_start = _cell(min_lat, min_lon)
        lat_end, lon_end = _cell(max_lat, max_lon)
        for cell_lat in range(lat_start, lat_end + 1):
            for cell_lon in range(lon_start, lon_end + 1):
                grid[(cell_lat, cell_lon)].append(index)
    return grid


def _nearby_segments(
    grid: dict[tuple[int, int], list[int]], lat: float, lon: float
) -> set[int]:
    """Segment indices in the cells overlapping the station's corridor box."""
    lat_delta = CORRIDOR_MILES / MILES_PER_LAT_DEGREE
    lon_delta = CORRIDOR_MILES / (
        MILES_PER_LAT_DEGREE * max(math.cos(math.radians(lat)), 0.1)
    )

    lat_start, lon_start = _cell(lat - lat_delta, lon - lon_delta)
    lat_end, lon_end = _cell(lat + lat_delta, lon + lon_delta)

    segments: set[int] = set()
    for cell_lat in range(lat_start, lat_end + 1):
        for cell_lon in range(lon_start, lon_end + 1):
            segments.update(grid.get((cell_lat, cell_lon), ()))
    return segments


def _distance_to_segment(
    lat: float,
    lon: float,
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> tuple[float, float]:
    """Return (miles to segment, fraction along segment)."""
    cos_lat = math.cos(math.radians(lat))
    x1 = math.radians(lon1 - lon) * cos_lat * EARTH_RADIUS_MILES
    y1 = math.radians(lat1 - lat) * EARTH_RADIUS_MILES
    x2 = math.radians(lon2 - lon) * cos_lat * EARTH_RADIUS_MILES
    y2 = math.radians(lat2 - lat) * EARTH_RADIUS_MILES

    dx, dy = x2 - x1, y2 - y1
    length_squared = dx * dx + dy * dy
    if length_squared <= 0:
        fraction = 0.0
    else:
        fraction = -(x1 * dx + y1 * dy) / length_squared
        fraction = max(0.0, min(1.0, fraction))

    closest_x = x1 + fraction * dx
    closest_y = y1 + fraction * dy
    return math.hypot(closest_x, closest_y), fraction


def _dedupe(candidates: list[CandidateStation]) -> list[CandidateStation]:
    """Keep the cheapest station in each 0.01-mile bucket."""
    by_mile: dict[float, CandidateStation] = {}
    for candidate in candidates:
        bucket = round(candidate.mile_marker, 2)
        current = by_mile.get(bucket)
        if current is None or candidate.price < current.price:
            by_mile[bucket] = candidate
    return sorted(by_mile.values(), key=lambda item: item.mile_marker)


def select_corridor_stations(
    route: Route,
    stations: Iterable[StationPoint] | None = None,
) -> list[CandidateStation]:
    """Return stations within ``CORRIDOR_MILES`` of the route.

    Mile markers are measured along the route and scaled so the last marker
    matches OSRM's reported distance.
    """
    coordinates = np.asarray(route.coordinates, dtype=float)
    if coordinates.ndim != 2 or len(coordinates) < 2:
        return []

    lons = coordinates[:, 0]
    lats = coordinates[:, 1]

    cumulative = _cumulative_miles(lats, lons)
    if cumulative[-1] > 0:
        cumulative *= route.distance_miles / cumulative[-1]

    grid = _segment_grid(lats, lons)
    source = list(stations) if stations is not None else load_stations()

    candidates: list[CandidateStation] = []
    for station in source:
        best_distance = math.inf
        best_mile = 0.0

        for index in _nearby_segments(grid, station.lat, station.lon):
            distance, fraction = _distance_to_segment(
                station.lat,
                station.lon,
                float(lats[index]),
                float(lons[index]),
                float(lats[index + 1]),
                float(lons[index + 1]),
            )
            if distance < best_distance:
                best_distance = distance
                best_mile = float(
                    cumulative[index]
                    + fraction * (cumulative[index + 1] - cumulative[index])
                )

        if best_distance <= CORRIDOR_MILES:
            candidates.append(
                CandidateStation(
                    opis_id=station.opis_id,
                    name=station.name,
                    address=station.address,
                    city=station.city,
                    state=station.state,
                    lat=station.lat,
                    lon=station.lon,
                    price=station.price,
                    mile_marker=best_mile,
                    distance_to_route_miles=best_distance,
                )
            )

    result = _dedupe(candidates)
    logger.info(
        "corridor: %s of %s stations within %.1f miles",
        len(result),
        len(source),
        CORRIDOR_MILES,
    )
    return result
