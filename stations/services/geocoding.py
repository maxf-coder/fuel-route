"""Resolve a free-text US location with Photon, falling back to Nominatim."""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from stations.geo import inside_usa
from stations.services.http import UpstreamError, UpstreamServerError, get_json

logger = logging.getLogger(__name__)

_CACHE_PREFIX = "geocode:v2:"
_PHOTON_DOWN_KEY = "geocode:photon-down:v1"
_PHOTON_DOWN_SECONDS = 300
# Nominatim's public policy allows at most one request per second.
_NOMINATIM_MIN_INTERVAL = 1.1
_NOMINATIM_LOCK = threading.Lock()
_NOMINATIM_LAST_CALL = 0.0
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
    raw = f"{settings.PHOTON_URL}|{settings.NOMINATIM_URL}|{text.lower()}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"{_CACHE_PREFIX}{digest}"


def _timeout() -> tuple[float, float]:
    return (
        settings.GEOCODE_TIMEOUT_CONNECT,
        settings.GEOCODE_TIMEOUT_READ,
    )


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


def _place_from_photon(text: str, data: object) -> Place:
    if not isinstance(data, dict):
        raise UpstreamServerError("Photon returned an unexpected response.")

    features = data.get("features") or []
    if not isinstance(features, list):
        raise UpstreamServerError("Photon returned an unexpected response.")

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

        return Place(
            input=text,
            lat=lat,
            lon=lon,
            label=_label(properties, text),
        )

    raise GeocodingError(f"Could not geocode {text!r} inside the USA.")


def _address_label(address: dict, fallback: str) -> str:
    locality = (
        address.get("city")
        or address.get("town")
        or address.get("village")
        or address.get("hamlet")
        or address.get("county")
    )
    parts = [locality, address.get("state"), address.get("country")]
    label = ", ".join(
        dict.fromkeys(
            str(part).strip()
            for part in parts
            if part and str(part).strip()
        )
    )
    return label or fallback


def _place_from_nominatim(text: str, data: object) -> Place:
    if not isinstance(data, list):
        raise UpstreamServerError("Nominatim returned an unexpected response.")

    for item in data:
        if not isinstance(item, dict):
            continue
        address = item.get("address") or {}
        if not isinstance(address, dict):
            continue
        country_code = str(address.get("country_code") or "").lower()
        if country_code and country_code != "us":
            continue

        try:
            lat = float(item["lat"])
            lon = float(item["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not inside_usa(lat, lon):
            continue

        return Place(
            input=text,
            lat=lat,
            lon=lon,
            label=_address_label(address, text),
        )

    raise GeocodingError(f"Could not geocode {text!r} inside the USA.")


def _geocode_with_photon(
    text: str, session: requests.Session | None
) -> Place:
    data = get_json(
        settings.PHOTON_URL,
        {"q": text, "limit": 5, "lang": "en"},
        session=session,
        attempts=1,
        timeout=_timeout(),
    )
    return _place_from_photon(text, data)


def _geocode_with_nominatim(
    text: str, session: requests.Session | None
) -> Place:
    global _NOMINATIM_LAST_CALL

    # Serialize calls and respect the 1 request/second usage policy.
    with _NOMINATIM_LOCK:
        wait = _NOMINATIM_MIN_INTERVAL - (
            time.monotonic() - _NOMINATIM_LAST_CALL
        )
        if wait > 0:
            time.sleep(wait)
        try:
            data = get_json(
                settings.NOMINATIM_URL,
                {
                    "q": text,
                    "format": "jsonv2",
                    "limit": 5,
                    "countrycodes": "us",
                    "addressdetails": 1,
                },
                session=session,
                attempts=2,
                timeout=_timeout(),
            )
        finally:
            _NOMINATIM_LAST_CALL = time.monotonic()
    return _place_from_nominatim(text, data)


def resolve_location(
    value: str, *, session: requests.Session | None = None
) -> Place:
    """Resolve ``"lat,lon"`` or a free-text location to a US coordinate.

    Photon is tried first. If it is unavailable, Nominatim is used once.
    Successful results are cached so repeated inputs skip both providers.
    """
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

    place: Place | None = None
    if not cache.get(_PHOTON_DOWN_KEY):
        try:
            place = _geocode_with_photon(text, session)
        except UpstreamError as exc:
            # Skip Photon for a few minutes instead of paying its timeout
            # on every geocode while the provider is down.
            cache.set(_PHOTON_DOWN_KEY, True, _PHOTON_DOWN_SECONDS)
            logger.warning(
                "Photon geocoding failed (%s); trying Nominatim", exc
            )

    if place is None:
        try:
            place = _geocode_with_nominatim(text, session)
        except UpstreamError as fallback_exc:
            raise GeocodingServiceError(
                "Geocoding service is unavailable."
            ) from fallback_exc

    cache.set(
        key,
        {"lat": place.lat, "lon": place.lon, "label": place.label},
        settings.GEOCODE_CACHE_SECONDS,
    )
    return place


def reset_cache() -> None:
    """Clear cached geocodes (used by tests)."""
    cache.clear()
