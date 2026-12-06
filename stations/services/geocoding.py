"""Resolve a free-text US location with Photon, with a small result cache."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from stations.geo import inside_usa
from stations.services.http import UpstreamError, get_json

_CACHE_PREFIX = "geocode:v1:"
_COORD_RE = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$"
)
_HAS_COUNTRY_RE = re.compile(
    r"\b(?:usa|u\.s\.a\.?|united states)\b", re.IGNORECASE
)


class GeocodingError(RuntimeError):
    """The input could not be resolved to a location inside the USA."""


class GeocodingServiceError(RuntimeError):
    """The geocoding provider failed or is unavailable."""


@dataclass(frozen=True)
class Place:
    input: str
    lat: float
    lon: float
    label: str = ""


def parse_coordinates(value: str) -> tuple[float, float] | None:
    """Return ``(lat, lon)`` when the input is a plain coordinate pair."""
    match = _COORD_RE.match(value or "")
    if not match:
        return None
    return float(match.group(1)), float(match.group(2))


def _cache_key(text: str) -> str:
    raw = f"{settings.PHOTON_URL}|{text.lower()}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"{_CACHE_PREFIX}{digest}"


def _label(properties: dict, fallback: str) -> str:
    parts = [
        properties.get("name"),
        properties.get("city"),
        properties.get("state"),
        properties.get("country"),
    ]
    label = ", ".join(
        dict.fromkeys(
            str(part).strip()
            for part in parts
            if part and str(part).strip()
        )
    )
    return label or fallback


def resolve_location(
    value: str, *, session: requests.Session | None = None
) -> Place:
    """Resolve ``"lat,lon"`` or a free-text location to a US coordinate."""
    text = (value or "").strip()
    if not text:
        raise GeocodingError("Location is empty.")

    coordinates = parse_coordinates(text)
    if coordinates is not None:
        lat, lon = coordinates
        if not inside_usa(lat, lon):
            raise GeocodingError(
                f"Coordinates {text!r} are outside the contiguous USA."
            )
        return Place(input=text, lat=lat, lon=lon, label=text)

    key = _cache_key(text)
    cached = cache.get(key)
    if isinstance(cached, dict):
        try:
            return Place(
                input=text,
                lat=float(cached["lat"]),
                lon=float(cached["lon"]),
                label=str(cached.get("label") or text),
            )
        except (KeyError, TypeError, ValueError):
            cache.delete(key)

    query = text
    try:
        data = get_json(
            settings.PHOTON_URL,
            {"q": query, "limit": 5, "lang": "en"},
            session=session,
        )
    except UpstreamError as exc:
        raise GeocodingServiceError(
            "Geocoding service is unavailable."
        ) from exc

    if not isinstance(data, dict):
        raise GeocodingServiceError(
            "Geocoding service returned an unexpected response."
        )

    features = data.get("features") or []
    if not isinstance(features, list):
        raise GeocodingServiceError(
            "Geocoding service returned an unexpected response."
        )

    for feature in features:
        if not isinstance(feature, dict):
            continue
        properties = feature.get("properties") or {}
        if not isinstance(properties, dict):
            continue
        if str(properties.get("countrycode", "")).upper() != "US":
            continue

        geometry = feature.get("geometry") or {}
        if not isinstance(geometry, dict):
            continue
        coordinates = geometry.get("coordinates") or []
        try:
            lon, lat = float(coordinates[0]), float(coordinates[1])
        except (TypeError, ValueError, IndexError):
            continue
        if not inside_usa(lat, lon):
            continue

        label = _label(properties, text)
        cache.set(
            key,
            {"lat": lat, "lon": lon, "label": label},
            settings.GEOCODE_CACHE_SECONDS,
        )
        return Place(input=text, lat=lat, lon=lon, label=label)

    raise GeocodingError(f"Could not geocode {text!r} inside the USA.")


def reset_cache() -> None:
    """Clear cached geocodes (used by tests)."""
    cache.clear()
