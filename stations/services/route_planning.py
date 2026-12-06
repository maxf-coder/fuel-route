"""Orchestrate one route request from two locations to a fuel plan."""

from __future__ import annotations

from dataclasses import dataclass

from stations.services.corridor import CandidateStation, select_corridor_stations
from stations.services.geocoding import Place, resolve_location
from stations.services.planner import FuelPlan, plan_fuel
from stations.services.routing import Route, fetch_route


@dataclass(frozen=True)
class RoutePlan:
    start: Place
    finish: Place
    route: Route
    stations: list[CandidateStation]
    fuel: FuelPlan


def build_route_plan(start: str, finish: str) -> RoutePlan:
    """Geocode both ends, fetch the route, then plan the cheapest fuel."""
    origin = resolve_location(start)
    destination = resolve_location(finish)
    route = fetch_route(origin, destination)
    stations = select_corridor_stations(route)
    fuel = plan_fuel(route.distance_miles, stations)
    return RoutePlan(
        start=origin,
        finish=destination,
        route=route,
        stations=stations,
        fuel=fuel,
    )
