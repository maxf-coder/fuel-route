"""Fill town-center gaps in data/us_city_centroids.csv with ArcGIS.

The Census/GeoNames build in ``build_city_centroids.py`` misses a few dozen
small unincorporated places (Breezewood PA, Raphine VA, Kingdom City MO, ...).
Without a town center those stations cannot fall back to ``city_centroid``.

This script:

1. reads the same OPIS CSV used by the importer,
2. finds US city/state pairs that are missing from the centroid CSV,
3. geocodes each one with the public ArcGIS World Geocoding Service,
4. validates the point against the state bounding box, and
5. appends it with ``source=arcgis_place``.

ArcGIS is used offline only for this one-time backfill. The API itself uses
Photon for request-time geocoding.

Run after build_city_centroids.py:

    uv run python scripts/backfill_city_centroids.py --dry-run
    uv run python scripts/backfill_city_centroids.py
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stations.geo import (  # noqa: E402
    STATE_BBOXES,
    STATE_NAMES,
    inside_state,
    normalize_city,
)

DEFAULT_STATIONS = ROOT / "data" / "fuel-prices-for-be-assessment.csv"
DEFAULT_CENTROIDS = ROOT / "data" / "us_city_centroids.csv"

ARCGIS_URL = (
    "https://geocode.arcgis.com/arcgis/rest/services/World/"
    "GeocodeServer/findAddressCandidates"
)
HEADERS = {
    "User-Agent": "fuel-route-geocoder/0.1 (Spotter back-end assessment)"
}
CANADA = {
    "AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT",
}


def load_inputs(
    stations_path: Path, centroids_path: Path
) -> tuple[list[tuple[str, str]], pd.DataFrame]:
    stations = pd.read_csv(
        stations_path, dtype=str, keep_default_na=False, encoding="utf-8-sig"
    )
    stations.columns = stations.columns.str.strip()
    for column in ("City", "State"):
        stations[column] = (
            stations[column].str.replace(r"\s+", " ", regex=True).str.strip()
        )
    stations["State"] = stations["State"].str.upper()
    stations = stations[~stations["State"].isin(CANADA)]
    stations = stations[(stations["City"] != "") & (stations["State"] != "")]

    pairs = sorted(
        {
            (state, city)
            for state, city in zip(stations["State"], stations["City"])
            if state in STATE_BBOXES
        }
    )

    centroids = pd.read_csv(
        centroids_path, dtype=str, keep_default_na=False, encoding="utf-8-sig"
    )
    # CityCentroidIndex in geocode_stations keys on normalize_city(city_name),
    # falling back to city_key when city_name is empty.
    have = set()
    for _, row in centroids.iterrows():
        name = (row["city_name"] or "").strip() or row["city_key"]
        have.add((row["state"].upper(), normalize_city(name)))
    missing = [
        (state, city)
        for state, city in pairs
        if (state, normalize_city(city)) not in have
    ]
    return missing, centroids


def geocode_city(
    session: requests.Session, state: str, city: str, min_score: float
) -> tuple[float, float, float, str] | None:
    response = session.get(
        ARCGIS_URL,
        params={
            "SingleLine": f"{city}, {STATE_NAMES.get(state, state)}, USA",
            "f": "json",
            "maxLocations": 5,
            "countryCode": "USA",
            "outFields": "Match_addr,Addr_type,Score",
            "forStorage": "false",
        },
        timeout=30,
    )
    response.raise_for_status()

    best = None
    for candidate in response.json().get("candidates", []):
        location = candidate.get("location") or {}
        lat, lon = location.get("y"), location.get("x")
        if lat is None or lon is None:
            continue
        score = float(candidate.get("score") or 0)
        if score < min_score or not inside_state(float(lat), float(lon), state):
            continue
        if best is None or score > best[0]:
            best = (score, float(lat), float(lon), candidate.get("address", ""))
    return best


def geocode_with_retries(
    session: requests.Session, state: str, city: str, min_score: float
) -> tuple[float, float, float, str] | None:
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            return geocode_city(session, state, city, min_score)
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            last_error = exc
            time.sleep(1.5 * (attempt + 1))
    print(f"  ERROR {state} {city}: {last_error}", file=sys.stderr)
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", type=Path, default=DEFAULT_STATIONS)
    parser.add_argument("--centroids", type=Path, default=DEFAULT_CENTROIDS)
    parser.add_argument("--min-score", type=float, default=80.0)
    parser.add_argument("--sleep", type=float, default=0.2)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    missing, centroids = load_inputs(args.stations, args.centroids)
    if args.limit:
        missing = missing[: args.limit]

    print(f"missing city/state pairs: {len(missing)}", file=sys.stderr)
    if args.dry_run:
        for state, city in missing:
            print(f"  {state} {city}")
        return

    session = requests.Session()
    session.headers.update(HEADERS)

    rows = []
    not_found = []
    for index, (state, city) in enumerate(missing, 1):
        hit = geocode_with_retries(session, state, city, args.min_score)
        if hit is None:
            not_found.append((state, city))
            print(f"  {index}/{len(missing)} {state} {city}: NOT FOUND")
        else:
            score, lat, lon, address = hit
            rows.append(
                {
                    "state": state,
                    "city_key": normalize_city(city),
                    "city_name": city,
                    "lat": f"{lat:.6f}",
                    "lon": f"{lon:.6f}",
                    "source": "arcgis_place",
                }
            )
            print(
                f"  {index}/{len(missing)} {state} {city}: "
                f"{lat:.6f},{lon:.6f} score={score:.0f} ({address})"
            )
        time.sleep(args.sleep)

    if rows:
        combined = pd.concat([centroids, pd.DataFrame(rows)], ignore_index=True)
        combined = combined.drop_duplicates(
            subset=["state", "city_name"], keep="first"
        )
        combined = combined.sort_values(
            ["state", "city_name"], kind="stable"
        )
        args.centroids.parent.mkdir(parents=True, exist_ok=True)
        combined.to_csv(args.centroids, index=False)
        print(
            f"appended {len(rows)} rows; {args.centroids} now has "
            f"{len(combined)} rows"
        )
    else:
        print("no rows appended")

    if not_found:
        print(f"still missing {len(not_found)}: {not_found}", file=sys.stderr)


if __name__ == "__main__":
    main()
