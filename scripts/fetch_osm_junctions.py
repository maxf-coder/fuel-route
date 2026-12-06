"""Fetch US motorway junctions from Overpass.

This is the one-off script that produced data/osm/junctions.csv.

Many OPIS addresses are written as highway exits ("I-95 EXIT 123"), so the
geocoder needs the coordinates of exit nodes. The lower 48 is covered with a
6-degree grid, and each tile is cached so the fetch is resumable.

Run from the repository root:
    uv run python scripts/fetch_osm_junctions.py
    uv run python scripts/fetch_osm_junctions.py --dry-run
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

OUTPUT = ROOT / "data" / "osm" / "junctions.csv"
CACHE = ROOT / "data" / "osm" / "cache" / "junctions"

DEFAULT_URL = "https://maps.vk.com/osm/tools/overpass/api/interpreter"
DEFAULT_STEP = 6.0

LAT_MIN, LAT_MAX = 24.0, 50.0
LON_MIN, LON_MAX = -125.0, -66.0

HEADERS = {"User-Agent": "fuel-route-geocoder/0.1 (Spotter back-end assessment)"}


def intersects_state(south: float, west: float, north: float, east: float) -> bool:
    for min_lat, max_lat, min_lon, max_lon in STATE_BBOXES.values():
        if max_lat >= south and min_lat <= north and max_lon >= west and min_lon <= east:
            return True
    return False


def tiles(step: float) -> list[tuple[float, float, float, float]]:
    out = []
    lat = LAT_MIN
    while lat < LAT_MAX:
        lon = LON_MIN
        while lon < LON_MAX:
            south, north = lat, min(lat + step, LAT_MAX)
            west, east = lon, min(lon + step, LON_MAX)
            if intersects_state(south, west, north, east):
                out.append((south, west, north, east))
            lon += step
        lat += step
    return out


def query_for(tile: tuple[float, float, float, float]) -> str:
    south, west, north, east = tile
    return (
        "[out:json][timeout:180];"
        f'node["highway"="motorway_junction"]({south},{west},{north},{east});'
        "out body;"
    )


def fetch_tile(
    tile: tuple[float, float, float, float], url: str, force: bool
) -> tuple[tuple, int]:
    south, west, _, _ = tile
    path = CACHE / f"{south:g}_{west:g}.json"
    if path.exists() and not force:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return tile, len(data.get("elements", []))
        except json.JSONDecodeError:
            path.unlink()

    query = query_for(tile)
    for attempt in range(8):
        try:
            time.sleep(0.5)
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
                    f"non-JSON ({response.status_code}): {response.text[:60]!r}"
                ) from exc
            path.write_text(json.dumps(data), encoding="utf-8")
            return tile, len(data.get("elements", []))
        except (requests.RequestException, RuntimeError) as exc:
            wait = min(2**attempt, 30)
            print(f"{tile}: {exc}; retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)

    print(f"GIVING UP {tile}", file=sys.stderr)
    return tile, -1


def build_csv(all_tiles: list[tuple[float, float, float, float]]) -> int:
    seen: set[int] = set()
    rows = []
    for tile in all_tiles:
        south, west, _, _ = tile
        path = CACHE / f"{south:g}_{west:g}.json"
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for element in data.get("elements", []):
            if element["id"] in seen:
                continue
            seen.add(element["id"])
            tags = element.get("tags", {})
            rows.append(
                {
                    "osm_id": element["id"],
                    "lat": element["lat"],
                    "lon": element["lon"],
                    "ref": tags.get("ref", ""),
                    "name": tags.get("name", ""),
                }
            )

    rows.sort(key=lambda row: row["osm_id"])
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["osm_id", "lat", "lon", "ref", "name"])
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help="Overpass interpreter URL")
    parser.add_argument(
        "--step", type=float, default=DEFAULT_STEP, help="grid size in degrees"
    )
    parser.add_argument(
        "--force", action="store_true", help="ignore the cache and refetch every tile"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the query plan and exit without calling Overpass",
    )
    args = parser.parse_args()

    all_tiles = tiles(args.step)
    if args.dry_run:
        print(f"tiles to fetch: {len(all_tiles)}")
        print(f"cache directory: {CACHE}")
        print(f"output: {OUTPUT}")
        print("sample query:")
        print(query_for(all_tiles[0]))
        return

    CACHE.mkdir(parents=True, exist_ok=True)
    print(f"fetching {len(all_tiles)} tiles", file=sys.stderr)

    failed = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {
            pool.submit(fetch_tile, tile, args.url, args.force): tile
            for tile in all_tiles
        }
        for future in as_completed(futures):
            tile, count = future.result()
            print(f"  {tile}: {count}", file=sys.stderr)
            if count < 0:
                failed.append(tile)

    total = build_csv(all_tiles)
    print(f"wrote {OUTPUT} with {total} junctions", file=sys.stderr)
    if failed:
        print(f"failed tiles: {failed}", file=sys.stderr)


if __name__ == "__main__":
    main()
