"""Load station rows from SQLite once per process."""

from __future__ import annotations

from dataclasses import dataclass

from stations.models import Station


@dataclass(frozen=True)
class StationPoint:
    opis_id: str
    name: str
    address: str
    city: str
    state: str
    lat: float
    lon: float
    price: float


_CACHE: list[StationPoint] | None = None


def load_stations() -> list[StationPoint]:
    """Return every geocoded station, cached for the life of the process."""
    global _CACHE
    if _CACHE is None:
        rows = (
            Station.objects.exclude(lat__isnull=True)
            .exclude(lon__isnull=True)
            .order_by("opis_id")
            .values_list(
                "opis_id",
                "name",
                "address",
                "city",
                "state",
                "lat",
                "lon",
                "price",
            )
        )
        _CACHE = [
            StationPoint(
                opis_id=opis_id,
                name=name,
                address=address,
                city=city,
                state=state,
                lat=float(lat),
                lon=float(lon),
                price=float(price),
            )
            for opis_id, name, address, city, state, lat, lon, price in rows
        ]
    return _CACHE


def reset_station_cache() -> None:
    """Clear the process cache (used by tests)."""
    global _CACHE
    _CACHE = None
