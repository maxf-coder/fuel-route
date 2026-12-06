"""Fetch a driving route from OSRM."""

from __future__ import annotations

from dataclasses import dataclass

import requests
from django.conf import settings

from stations.services.geocoding import Place
from stations.services.http import (
    UpstreamClientError,
    UpstreamServerError,
    get_json,
)

METERS_PER_MILE = 1609.344


class RoutingError(RuntimeError):
    """The routing request was valid but no route could be built."""


class RoutingServiceError(RuntimeError):
    """The routing provider failed or is unavailable."""


@dataclass(frozen=True)
class Route:
    distance_miles: float
    duration_seconds: float
    # (lon, lat) pairs in OSRM order, ready for GeoJSON.
    coordinates: list[tuple[float, float]]


def fetch_route(
    start: Place,
    finish: Place,
    *,
    session: requests.Session | None = None,
) -> Route:
    """Make exactly one OSRM route call and normalise the response."""
    base = settings.OSRM_BASE_URL.rstrip("/")
    coordinates = f"{start.lon},{start.lat};{finish.lon},{finish.lat}"
    url = f"{base}/route/v1/driving/{coordinates}"

    try:
        data = get_json(
            url,
            {
                "overview": "full",
                "geometries": "geojson",
                "steps": "false",
                "alternatives": "false",
            },
            session=session,
        )
    except UpstreamClientError as exc:
        raise RoutingError("Routing request was rejected.") from exc
    except UpstreamServerError as exc:
        raise RoutingServiceError("Routing service is unavailable.") from exc

    if not isinstance(data, dict):
        raise RoutingServiceError("Routing service returned an unexpected response.")

    if data.get("code") != "Ok":
        message = data.get("message") or f"Routing failed ({data.get('code')})."
        raise RoutingError(message)

    routes = data.get("routes") or []
    if not isinstance(routes, list) or not routes:
        raise RoutingError("No driving route found.")

    route = routes[0]
    if not isinstance(route, dict):
        raise RoutingServiceError("Routing service returned an unexpected response.")

    try:
        distance_meters = float(route.get("distance") or 0)
        duration_seconds = float(route.get("duration") or 0)
    except (TypeError, ValueError) as exc:
        raise RoutingServiceError(
            "Routing service returned invalid route data."
        ) from exc

    if distance_meters <= 0:
        raise RoutingError("Start and finish are the same location.")

    geometry = route.get("geometry") or {}
    if not isinstance(geometry, dict):
        raise RoutingServiceError("Routing service returned invalid geometry.")
    raw_coordinates = geometry.get("coordinates") or []
    try:
        points = [
            (float(point[0]), float(point[1])) for point in raw_coordinates
        ]
    except (TypeError, ValueError, IndexError) as exc:
        raise RoutingServiceError(
            "Routing service returned invalid geometry."
        ) from exc
    if len(points) < 2:
        raise RoutingServiceError("Routing service returned an empty route.")

    return Route(
        distance_miles=distance_meters / METERS_PER_MILE,
        duration_seconds=duration_seconds,
        coordinates=points,
    )
