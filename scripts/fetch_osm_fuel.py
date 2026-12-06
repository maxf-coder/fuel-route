"""Fetch all US amenity=fuel POIs from Overpass.

This is the one-off script that produced data/osm/fuel_pois.csv.

It asks Overpass for every fuel station inside each state's bounding box,
caches each state's JSON response, and writes one deduplicated CSV.

Run from the repository root:
    uv run python scripts/fetch_osm_fuel.py
    uv run python scripts/fetch_osm_fuel.py --dry-run
    uv run python scripts/fetch_osm_fuel.py --force

The cache makes the download resumable: an interrupted run keeps the
states it already finished. Raw OSM data is licensed under ODbL.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stations.geo import STATE_BBOXES  # noqa: E402

OUTPUT = ROOT / "data" / "osm" / "fuel_pois.csv"
CACHE = ROOT / "data" / "osm" / "cache" / "fuel"

# The main overpass-api.de instance is often busy. This mirror is documented
# as free for this kind of one-off extraction. Override with --url.
DEFAULT_URL = "https://maps.vk.com/osm/tools/overpass/api/interpreter"

HEADERS = {
    "User-Agent": "fuel-route-geocoder/0.1 (Spotter back-end assessment)"
}

TAG_FIELDS = [
    "name",
    "brand",
    "operator",
    "addr:housenumber",
    "addr:street",
    "addr:city",
    "addr:state",
    "addr:postcode",
]


def query_for(bbox: tuple[float, float, float, float]) -> str:
    min_lat, max_lat, min_lon, max_lon = bbox
    return (
        "[out:json][timeout:180];"
        f'nwr["amenity"="fuel"]({min_lat},{min_lon},{max_lat},{max_lon});'
        "out center tags;"
    )


def fetch_state(
    state: str,
    bbox: tuple[float, float, float, float],
    url: str,
    force: bool,
) -> tuple[str, int]:
    path = CACHE / f"{state}.json"
    if path.exists() and not force:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return state, len(data.get("elements", []))
        except json.JSONDecodeError:
            path.unlink()

    query = query_for(bbox)
    for attempt in range(10):
        try:
            response = requests.post(
                url, data={"data": query}, headers=HEADERS, timeout=300
            )
            if response.status_code == 429 or response.status_code >= 500:
                raise RuntimeError(f"HTTP {response.status_code}")
            response.raise_for_status()
            try:
                data = response.json()
            except ValueError as exc:
                raise RuntimeError(
                    f"non-JSON response ({response.status_code}): "
                    f"{response.text[:80]!r}"
                ) from exc
            path.write_text(json.dumps(data), encoding="utf-8")
            return state, len(data.get("elements", []))
        except (requests.RequestException, RuntimeError) as exc:
            wait = min(2**attempt, 60)
            print(f"{state}: {exc}; retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)

    raise RuntimeError(f"failed to fetch {state}")


def build_csv() -> int:
    seen: set[tuple[str, int]] = set()
    rows: list[dict[str, object]] = []
    for state in sorted(STATE_BBOXES):
        path = CACHE / f"{state}.json"
        if not path.exists():
            print(f"missing cache for {state}", file=sys.stderr)
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for element in data.get("elements", []):
            key = (element["type"], element["id"])
            if key in seen:
                continue
            seen.add(key)
            center = element.get("center") or element
            lat = center.get("lat")
            lon = center.get("lon")
            if lat is None or lon is None:
                continue
            tags = element.get("tags", {})
            row = {
                "osm_type": element["type"],
                "osm_id": element["id"],
                "lat": lat,
                "lon": lon,
            }
            for field in TAG_FIELDS:
                row[field] = tags.get(field, "")
            rows.append(row)

    rows.sort(key=lambda row: (row["addr:state"], row["osm_type"], row["osm_id"]))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=["osm_type", "osm_id", "lat", "lon", *TAG_FIELDS]
        )
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help="Overpass interpreter URL")
    parser.add_argument(
        "--force", action="store_true", help="ignore the cache and refetch every state"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the query plan and exit without calling Overpass",
    )
    args = parser.parse_args()

    if args.dry_run:
        first = sorted(STATE_BBOXES)[0]
        print(f"states to fetch: {len(STATE_BBOXES)}")
        print(f"cache directory: {CACHE}")
        print(f"output: {OUTPUT}")
        print("sample query:")
        print(query_for(STATE_BBOXES[first]))
        return

    CACHE.mkdir(parents=True, exist_ok=True)
    print(f"fetching {len(STATE_BBOXES)} states", file=sys.stderr)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {
            pool.submit(fetch_state, state, bbox, args.url, args.force): state
            for state, bbox in sorted(STATE_BBOXES.items())
        }
        for future in as_completed(futures):
            state, count = future.result()
            print(f"  {state}: {count}", file=sys.stderr)

    total = build_csv()
    print(f"wrote {OUTPUT} with {total} unique POIs", file=sys.stderr)


if __name__ == "__main__":
    main()
