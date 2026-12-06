"""Build data/us_city_centroids.csv from official offline datasets.

This is the one-off script that produced the town-center lookup used as the
last-resort fallback in manage.py geocode_stations.

Sources, in priority order:
  1. Census Gazetteer 2023 incorporated places
  2. Census Gazetteer 2023 county subdivisions (townships, small towns)
  3. GeoNames cities500 (very small unincorporated places)
  4. Nominatim (optional, only for cities still missing)

The input ZIPs are downloaded to data/raw/ if they are not there yet. Names are
matched within the same state, using several normalized spellings, so a small
town with a slightly different name still resolves.

Run from the repository root:
    uv run python scripts/build_city_centroids.py
    uv run python scripts/build_city_centroids.py --dry-run
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import time
import unicodedata
import zipfile
from collections import Counter
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stations.geo import STATE_BBOXES  # noqa: E402

DEFAULT_RAW_DIR = ROOT / "data" / "raw"
DEFAULT_OUTPUT = ROOT / "data" / "us_city_centroids.csv"
DEFAULT_STATIONS = ROOT / "data" / "fuel-prices-for-be-assessment.csv"

URLS = {
    "places.zip": (
        "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
        "2023_Gazetteer/2023_Gaz_place_national.zip"
    ),
    "cousubs.zip": (
        "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
        "2023_Gazetteer/2023_Gaz_cousubs_national.zip"
    ),
    "cities500.zip": "https://download.geonames.org/export/dump/cities500.zip",
}

CANADA = {
    "AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT",
}

STATE_ABBR = {
    "AL": "Alabama", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine",
    "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri",
    "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota",
    "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming",
}

SUFFIX = re.compile(
    r"\s+(city|town|village|borough|township|cdp|municipality|"
    r"unified government|metro government|consolidated government|"
    r"urban county|balance|ccd|ut|county|parish|plantation|gore|grant)$",
    re.IGNORECASE,
)


def normalize_city(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = re.sub(r"\([^)]*\)", "", value)
    value = SUFFIX.sub("", value.strip().lower().replace("-", " "))
    value = value.replace("saint", "st").replace("mount", "mt").replace("fort", "ft")
    value = re.sub(r"[^a-z0-9 ]", "", value)
    return re.sub(r"\s+", " ", value).strip()


def variants(name: str) -> set[str]:
    """All plausible lookup keys for a place name."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = re.sub(r"\([^)]*\)", "", text).lower()
    text = text.replace("saint", "st").replace("mount", "mt").replace("fort", "ft")
    text = re.sub(r"[^a-z0-9 -]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    out: set[str] = set()
    current = text
    while True:
        out.add(current)
        out.add(current.replace("-", " "))
        out.add(current.replace(" ", ""))
        nxt = SUFFIX.sub("", current).strip()
        if nxt == current:
            break
        current = nxt
    for value in list(out):
        for part in value.split("-"):
            if part.strip():
                out.add(part.strip())
    return {value for value in out if value}


def load_zip_index(path: Path, lat_idx: int, lon_idx: int, name_idx: int) -> dict:
    index: dict[tuple[str, str], tuple[float, float]] = {}
    with zipfile.ZipFile(path) as archive:
        name = archive.namelist()[0]
        for line in archive.open(name):
            parts = line.decode("utf-8", "replace").rstrip("\n").split("\t")
            if parts[0] == "USPS":
                continue
            lat, lon = float(parts[lat_idx]), float(parts[lon_idx])
            for key in variants(parts[name_idx]):
                index.setdefault((parts[0], key), (lat, lon))
    return index


def load_geonames(path: Path) -> dict:
    index: dict[tuple[str, str], tuple[float, float]] = {}
    with zipfile.ZipFile(path) as archive:
        name = archive.namelist()[0]
        for line in archive.open(name):
            parts = line.decode("utf-8", "replace").rstrip("\n").split("\t")
            if len(parts) < 12 or parts[8] != "US":
                continue
            lat, lon = float(parts[4]), float(parts[5])
            for key in variants(parts[1]) | variants(parts[2]):
                index.setdefault((parts[10], key), (lat, lon))
    return index


def ensure_download(url: str, path: Path) -> None:
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    print(f"downloading {url}", file=sys.stderr)
    with requests.get(url, stream=True, timeout=120) as response:
        response.raise_for_status()
        with tmp.open("wb") as fh:
            for chunk in response.iter_content(1 << 20):
                fh.write(chunk)
    tmp.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--station-csv", type=Path, default=DEFAULT_STATIONS)
    parser.add_argument(
        "--nominatim",
        action="store_true",
        help="retry the live Nominatim fallback for cities not found offline",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the inputs and exit without downloading or writing",
    )
    args = parser.parse_args()

    if args.dry_run:
        print(f"station csv: {args.station_csv}")
        print(f"raw directory: {args.raw_dir}")
        print(f"output: {args.out}")
        for name, url in URLS.items():
            state = "present" if (args.raw_dir / name).exists() else "download"
            print(f"  {name}: {state} ({url})")
        return

    for name, url in URLS.items():
        ensure_download(url, args.raw_dir / name)

    stations = pd.read_csv(
        args.station_csv, dtype=str, keep_default_na=False, encoding="utf-8-sig"
    )
    stations.columns = stations.columns.str.strip()
    for column in ("City", "State"):
        stations[column] = (
            stations[column].str.replace(r"\s+", " ", regex=True).str.strip()
        )
    stations["State"] = stations["State"].str.upper()
    stations = stations[~stations["State"].isin(CANADA)]
    cities = sorted(set(zip(stations["State"], stations["City"])))
    print(f"unique city/state pairs: {len(cities)}", file=sys.stderr)

    places = load_zip_index(args.raw_dir / "places.zip", 10, 11, 3)
    subs = load_zip_index(args.raw_dir / "cousubs.zip", 9, 10, 3)
    geonames = load_geonames(args.raw_dir / "cities500.zip")

    rows: dict[tuple[str, str], tuple[float, float, str]] = {}
    missing: list[tuple[str, str]] = []
    for state, city in cities:
        hit = None
        source = None
        for index, label in (
            (places, "census_place"),
            (subs, "census_cousub"),
            (geonames, "geonames"),
        ):
            for key in variants(city):
                hit = index.get((state, key))
                if hit:
                    source = label
                    break
            if hit:
                break
        if hit:
            rows[(state, city)] = (hit[0], hit[1], source)
        else:
            missing.append((state, city))

    print(f"offline matched {len(rows)}, missing {len(missing)}", file=sys.stderr)

    if missing and not args.nominatim:
        print(
            f"{len(missing)} city pairs have no offline match; "
            "pass --nominatim to retry the live fallback",
            file=sys.stderr,
        )

    if args.nominatim:
        session = requests.Session()
        session.headers["User-Agent"] = (
            "fuel-route-geocoder/0.1 (Spotter back-end assessment)"
        )
        for i, (state, city) in enumerate(missing, 1):
            query = f"{city}, {STATE_ABBR.get(state, state)}, USA"
            lat = lon = None
            try:
                response = session.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={
                        "q": query,
                        "format": "jsonv2",
                        "limit": 3,
                        "countrycodes": "us",
                        "addressdetails": 1,
                    },
                    timeout=30,
                )
                response.raise_for_status()
                box = STATE_BBOXES.get(state)
                for item in response.json():
                    category = item.get("class") or item.get("category")
                    place_type = item.get("type")
                    if category not in {"place", "boundary"} and place_type not in {
                        "city", "town", "village", "hamlet",
                        "administrative", "suburb", "neighbourhood",
                    }:
                        continue
                    y, x = float(item["lat"]), float(item["lon"])
                    if box and not (
                        box[0] - 0.1 <= y <= box[1] + 0.1
                        and box[2] - 0.1 <= x <= box[3] + 0.1
                    ):
                        continue
                    lat, lon = y, x
                    break
            except Exception as exc:  # noqa: BLE001 - one-off script
                print(f"nominatim error {state} {city}: {exc}", file=sys.stderr)

            if lat is not None:
                rows[(state, city)] = (lat, lon, "nominatim")
            else:
                print(f"NO CENTROID {state} {city}", file=sys.stderr)
            time.sleep(1.1)
            if i % 25 == 0:
                print(f"nominatim {i}/{len(missing)}", file=sys.stderr)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["state", "city_key", "city_name", "lat", "lon", "source"])
        for (state, city), (lat, lon, source) in sorted(rows.items()):
            writer.writerow([state, normalize_city(city), city, lat, lon, source])

    print(f"wrote {args.out} with {len(rows)} rows", file=sys.stderr)
    print(Counter(value[2] for value in rows.values()), file=sys.stderr)


if __name__ == "__main__":
    main()
