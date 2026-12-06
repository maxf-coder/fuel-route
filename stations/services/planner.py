"""Greedy minimum-cost fuel planner for a fixed route.

The vehicle starts with a full tank (free) and burns one gallon every
``MPG`` miles. Only fuel bought along the route counts towards the cost.

At each stop we apply the standard optimal greedy rule:

* If a cheaper station is reachable on a full tank, buy just enough to
  reach the *first* such station and arrive empty.
* Otherwise this is the cheapest station we can reach, so fill the tank
  and drive to the cheapest station within range.

The finish is treated as a virtual target with a price of zero, so it is
always the last "cheaper" station to buy for.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterable

from stations.services.constants import EFFECTIVE_RANGE_MILES, MPG, TANK_GALLONS
from stations.services.corridor import CandidateStation

logger = logging.getLogger(__name__)

EPSILON = 1e-9
GALLONS_PER_MILE = 1.0 / MPG


@dataclass(frozen=True)
class FuelStop:
    opis_id: str
    name: str
    address: str
    city: str
    state: str
    lat: float
    lon: float
    price: float
    mile_marker: float
    gallons: float
    cost: float


@dataclass(frozen=True)
class FuelPlan:
    feasible: bool
    stops: list[FuelStop]
    total_cost: float
    total_gallons_purchased: float
    total_gallons: float
    reason: str = ""


def _stop(station: CandidateStation, gallons: float) -> FuelStop:
    return FuelStop(
        opis_id=station.opis_id,
        name=station.name,
        address=station.address,
        city=station.city,
        state=station.state,
        lat=station.lat,
        lon=station.lon,
        price=station.price,
        mile_marker=station.mile_marker,
        gallons=gallons,
        cost=gallons * station.price,
    )


def _targets_ahead(
    ordered: list[CandidateStation],
    index: int,
    position: float,
    distance: float,
) -> list[tuple[float, float, CandidateStation | None]]:
    """Return reachable stations plus the finish, ordered by mile marker."""
    limit = position + EFFECTIVE_RANGE_MILES
    targets: list[tuple[float, float, CandidateStation | None]] = []

    while index < len(ordered) and ordered[index].mile_marker <= limit + EPSILON:
        station = ordered[index]
        targets.append((station.mile_marker, station.price, station))
        index += 1

    if distance <= limit + EPSILON:
        targets.append((distance, 0.0, None))

    return targets


def plan_fuel(
    distance_miles: float,
    stations: Iterable[CandidateStation],
) -> FuelPlan:
    """Return the cheapest feasible set of fuel stops for the route."""
    distance = float(distance_miles)
    total_gallons = max(distance, 0.0) / MPG

    if distance <= 0:
        return FuelPlan(True, [], 0.0, 0.0, total_gallons)

    ordered = sorted(
        (
            station
            for station in stations
            if 0.0 < station.mile_marker < distance
        ),
        key=lambda station: station.mile_marker,
    )

    position = 0.0
    fuel = TANK_GALLONS
    price = float("-inf")  # the free full tank cannot be topped up
    current: CandidateStation | None = None
    index = 0
    stops: list[FuelStop] = []
    total_cost = 0.0
    total_purchased = 0.0

    while True:
        if distance - position <= fuel * MPG + EPSILON:
            break

        while (
            index < len(ordered)
            and ordered[index].mile_marker <= position + EPSILON
        ):
            index += 1

        targets = _targets_ahead(ordered, index, position, distance)
        if not targets:
            reason = (
                f"No fuel station within {EFFECTIVE_RANGE_MILES:.0f} miles "
                f"after mile {position:.0f}."
            )
            logger.info("fuel plan infeasible: %s", reason)
            return FuelPlan(False, [], 0.0, 0.0, total_gallons, reason)

        target = next(
            (item for item in targets if item[1] < price - EPSILON),
            None,
        )

        if target is not None:
            mile, target_price, station = target
            segment = mile - position
            needed = segment * GALLONS_PER_MILE - fuel

            if needed > EPSILON and current is not None:
                gallon_purchase = needed
                stops.append(_stop(current, gallon_purchase))
                total_cost += gallon_purchase * current.price
                total_purchased += gallon_purchase
                fuel += gallon_purchase

            fuel = max(0.0, fuel - segment * GALLONS_PER_MILE)
            position = mile
            price = target_price
            current = station
            if station is None:
                break
            continue

        # No cheaper station is reachable: this is the cheapest we can get,
        # so fill the tank before moving on.
        if current is not None:
            gallon_purchase = TANK_GALLONS - fuel
            if gallon_purchase > EPSILON:
                stops.append(_stop(current, gallon_purchase))
                total_cost += gallon_purchase * current.price
                total_purchased += gallon_purchase
            fuel = TANK_GALLONS

        mile, target_price, station = min(
            targets, key=lambda item: (item[1], item[0])
        )
        # The finish has price 0 and would have been a "cheaper" target.
        if station is None:
            break

        segment = mile - position
        fuel = max(0.0, fuel - segment * GALLONS_PER_MILE)
        position = mile
        price = target_price
        current = station

    logger.info(
        "fuel plan: %.1f miles, %s stops, $%.2f",
        distance,
        len(stops),
        total_cost,
    )
    return FuelPlan(
        True,
        stops,
        total_cost,
        total_purchased,
        total_gallons,
    )
