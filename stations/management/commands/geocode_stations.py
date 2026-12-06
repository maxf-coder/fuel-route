"""Geocode stations offline from OpenStreetMap fuel POIs and junctions.

Usage:
    uv run python manage.py geocode_stations --limit 50 --dry-run --report /tmp/sample.csv
    uv run python manage.py geocode_stations --report /tmp/all.csv

The command never calls a live geocoder.  It uses:
    data/osm/fuel_pois.csv
    data/osm/junctions.csv
    data/us_city_centroids.csv
"""

from __future__ import annotations

import csv
import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable, Iterator

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from stations.geo import STATE_BBOXES
from stations.models import Station

# ---------------------------------------------------------------------------
# Limits and validation
# ---------------------------------------------------------------------------

USA_LAT_MIN, USA_LAT_MAX = 24.0, 49.5
USA_LON_MIN, USA_LON_MAX = -125.0, -66.0
STATE_MARGIN = 0.1
MAX_CITY_MILES = 50.0
MAX_POI_MILES = 40.0
MAX_ADDRESS_MILES = 30.0
MAX_NAME_MILES = 10.0
MAX_BRAND_MILES = 10.0
MAX_BRAND_NO_EXIT_MILES = 6.0
MAX_EXIT_MILES = 3.0
MAX_JUNCTION_MILES = 35.0
NAME_SIMILARITY = 0.86
ADDRESS_SIMILARITY = 0.80


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 3958.7613
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


def inside_usa(lat: float, lon: float) -> bool:
    return USA_LAT_MIN <= lat <= USA_LAT_MAX and USA_LON_MIN <= lon <= USA_LON_MAX


def inside_state(lat: float, lon: float, state: str) -> bool:
    box = STATE_BBOXES.get(state.upper())
    if box is None:
        return False
    min_lat, max_lat, min_lon, max_lon = box
    return (
        min_lat - STATE_MARGIN <= lat <= max_lat + STATE_MARGIN
        and min_lon - STATE_MARGIN <= lon <= max_lon + STATE_MARGIN
    )


def valid_point(
    lat: float,
    lon: float,
    state: str,
    city_centroid: tuple[float, float] | None = None,
) -> bool:
    if not inside_usa(lat, lon) or not inside_state(lat, lon, state):
        return False
    if city_centroid is not None:
        if haversine_miles(lat, lon, *city_centroid) > MAX_CITY_MILES:
            return False
    return True


# ---------------------------------------------------------------------------
# Text normalization
# ---------------------------------------------------------------------------

_PUNCT_RE = re.compile(r"[^A-Z0-9 ]+")
_STORE_NUMBER_RE = re.compile(r"#\s*\d+|\b\d{3,}\b")
_SPACE_RE = re.compile(r"\s+")
_EXIT_RE = re.compile(r"\b(?:EXIT|EX)\s*#?\s*(\d{1,4})\s*([A-Z])?\b")
_STREET_RE = re.compile(r"^\s*(\d{1,6})\s+(.+)$")

_GENERIC = {
    "A", "AND", "THE", "OF", "AT", "ON",
    "TRAVEL", "TRUCK", "CENTER", "CENTERS", "STOP", "PLAZA", "FUEL", "GAS",
    "STATION", "CONVENIENCE", "STORE", "STORES", "STATIONSTORE", "CSTORE",
    "MART", "MARKET", "EXPRESS", "COUNTRY", "CORNER", "DIESEL", "AUTO",
    "SHOP", "FOOD", "SERVICE", "SERVICES", "LLC", "INC", "CO", "COMPANY",
    "DBA", "TRUCKSTOP", "HIGHWAY", "HWY", "ROAD", "RD", "EXIT", "EX",
    "NORTH", "SOUTH", "EAST", "WEST", "N", "S", "E", "W",
}

_BRANDS: dict[str, tuple[str, ...]] = {
    "circle k": ("CIRCLE K",),
    "pilot": ("PILOT FLYING J", "PILOT", "FLYING J"),
    "loves": ("LOVES", "LOVE S"),
    "ta": ("TRAVELCENTERS OF AMERICA", "TA"),
    "petro": ("PETRO",),
    "speedway": ("SPEEDWAY",),
    "racetrac": ("RACETRAC",),
    "raceway": ("RACEWAY",),
    "quiktrip": ("QUIKTRIP", "QUIK TRIP", "QT"),
    "sunstop": ("SUNSTOP",),
    "shell": ("SHELL",),
    "chevron": ("CHEVRON",),
    "citgo": ("CITGO",),
    "exxon": ("EXXONMOBIL", "EXXON"),
    "mobil": ("MOBIL",),
    "bp": ("BP",),
    "marathon": ("MARATHON",),
    "sinclair": ("SINCLAIR",),
    "valero": ("VALERO",),
    "diamond": ("DIAMOND",),
    "caseys": ("CASEYS", "CASEY S"),
    "kum & go": ("KUM AND GO", "KUM GO"),
    "bucees": ("BUCEES", "BUC EE S"),
    "wawa": ("WAWA",),
    "sheetz": ("SHEETZ",),
    "7 eleven": ("7 ELEVEN", "7ELEVEN"),
    "murphy": ("MURPHY USA", "MURPHY"),
    "kangaroo": ("KANGAROO",),
    "mapco": ("MAPCO",),
    "kwik trip": ("KWIK TRIP",),
    "holiday": ("HOLIDAY",),
    "maverik": ("MAVERIK",),
    "royal farms": ("ROYAL FARMS",),
    "sunoco": ("SUNOCO",),
    "phillips 66": ("PHILLIPS 66", "PHILLIPS"),
    "conoco": ("CONOCO",),
    "costco": ("COSTCO",),
    "sams club": ("SAMS CLUB", "SAM S CLUB"),
    "bjs": ("BJS", "BJ S"),
}


def _ascii(value: str) -> str:
    return unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()


def normalize_city(value: str) -> str:
    text = _ascii(value)
    text = re.sub(r"\([^)]*\)", "", text)
    text = text.lower().replace("-", " ")
    text = text.replace("saint", "st").replace("mount", "mt").replace("fort", "ft")
    text = re.sub(r"[^a-z0-9 ]", "", text)
    return _SPACE_RE.sub(" ", text).strip()


def normalize_name(value: str) -> str:
    text = _ascii(value).upper().replace("&", " AND ")
    text = _STORE_NUMBER_RE.sub(" ", text)
    text = _PUNCT_RE.sub(" ", text)
    tokens = [token for token in text.split() if token not in _GENERIC]
    return " ".join(tokens or text.split())


def normalize_street(value: str) -> str:
    text = _ascii(value).upper()
    for source, target in {
        " STREET": " ST", " AVENUE": " AVE", " ROAD": " RD",
        " BOULEVARD": " BLVD", " DRIVE": " DR", " HIGHWAY": " HWY",
        " LANE": " LN", " COURT": " CT", " PARKWAY": " PKWY",
        " NORTH": " N", " SOUTH": " S", " EAST": " E", " WEST": " W",
    }.items():
        text = text.replace(source, target)
    text = _PUNCT_RE.sub(" ", text)
    tokens = [token for token in text.split() if token not in {"THE", "AND", "OF"}]
    return " ".join(tokens)


def detect_brand(value: str) -> str | None:
    text = _ascii(value).upper().replace("&", " AND ")
    text = _PUNCT_RE.sub(" ", text)
    text = _SPACE_RE.sub(" ", text).strip()
    tokens = set(text.split())
    ordered = sorted(
        ((canonical, alias) for canonical, aliases in _BRANDS.items() for alias in aliases),
        key=lambda item: len(item[1].split()),
        reverse=True,
    )
    for canonical, alias in ordered:
        if " " in alias:
            if alias in text:
                return canonical
        elif alias in tokens:
            return canonical
    return None


def parse_exit(address: str) -> str | None:
    match = _EXIT_RE.search((address or "").upper())
    if not match:
        return None
    return match.group(1) + (match.group(2) or "")


def parse_street(address: str) -> tuple[str, str] | None:
    match = _STREET_RE.match(address or "")
    if not match:
        return None
    street = normalize_street(match.group(2))
    if not street:
        return None
    return str(int(match.group(1))), street


def name_similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    ratio = SequenceMatcher(None, left, right).ratio()
    left_tokens, right_tokens = set(left.split()), set(right.split())
    overlap = (
        len(left_tokens & right_tokens) / len(left_tokens | right_tokens)
        if left_tokens and right_tokens
        else 0.0
    )
    return max(ratio, overlap)


def is_chain_like(name: str, brand: str | None) -> bool:
    if not brand:
        return False
    tokens = normalize_name(name).split()
    return tokens[: len(brand.split())] == brand.upper().split()


# ---------------------------------------------------------------------------
# OSM data
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FuelPoi:
    osm_id: str
    lat: float
    lon: float
    name: str = ""
    brand: str = ""
    operator: str = ""
    housenumber: str = ""
    street: str = ""
    city: str = ""

    @property
    def name_key(self) -> str:
        return normalize_name(self.name)

    @property
    def brand_key(self) -> str:
        source = self.brand or self.name or self.operator
        return detect_brand(source) or normalize_name(source)

    @property
    def city_key(self) -> str:
        return normalize_city(self.city)

    @property
    def street_key(self) -> str:
        return normalize_street(self.street)


@dataclass(frozen=True)
class Junction:
    osm_id: str
    lat: float
    lon: float
    ref: str


@dataclass(frozen=True)
class Match:
    lat: float
    lon: float
    quality: str
    label: str = ""
    distance_miles: float = 0.0


class GridIndex:
    CELL = 0.5

    def __init__(self, items: Iterable):
        self.items = list(items)
        self._cells: dict[tuple[int, int], list] = defaultdict(list)
        for item in self.items:
            self._cells[self._cell(item.lat, item.lon)].append(item)

    def _cell(self, lat: float, lon: float) -> tuple[int, int]:
        return int(lat // self.CELL), int(lon // self.CELL)

    def near(self, lat: float, lon: float, radius_miles: float) -> Iterator[tuple]:
        span = radius_miles / 50.0 + self.CELL
        lat_min = int((lat - span) // self.CELL)
        lat_max = int((lat + span) // self.CELL)
        lon_min = int((lon - span) // self.CELL)
        lon_max = int((lon + span) // self.CELL)
        for cell_lat in range(lat_min, lat_max + 1):
            for cell_lon in range(lon_min, lon_max + 1):
                for item in self._cells.get((cell_lat, cell_lon), ()):
                    distance = haversine_miles(lat, lon, item.lat, item.lon)
                    if distance <= radius_miles:
                        yield item, distance


class JunctionIndex(GridIndex):
    def matching_exit(self, exit_ref: str, lat: float, lon: float) -> Iterator[tuple]:
        wanted = exit_ref.upper().replace(" ", "")
        base = re.sub(r"[A-Z]+$", "", wanted)
        for junction, distance in self.near(lat, lon, MAX_JUNCTION_MILES):
            ref = junction.ref.upper().replace(" ", "")
            if ref == wanted or re.sub(r"[A-Z]+$", "", ref) == base:
                yield junction, distance


def load_fuel_pois(path: Path) -> list[FuelPoi]:
    pois = []
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            try:
                lat, lon = float(row["lat"]), float(row["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            pois.append(
                FuelPoi(
                    osm_id=row.get("osm_id", ""),
                    lat=lat,
                    lon=lon,
                    name=row.get("name", ""),
                    brand=row.get("brand", ""),
                    operator=row.get("operator", ""),
                    housenumber=row.get("addr:housenumber", ""),
                    street=row.get("addr:street", ""),
                    city=row.get("addr:city", ""),
                )
            )
    return pois


def load_junctions(path: Path) -> list[Junction]:
    junctions = []
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            ref = (row.get("ref") or "").strip()
            if not ref:
                continue
            try:
                lat, lon = float(row["lat"]), float(row["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            junctions.append(
                Junction(
                    osm_id=row.get("osm_id", ""),
                    lat=lat,
                    lon=lon,
                    ref=ref,
                )
            )
    return junctions


class CityCentroidIndex:
    def __init__(self, path: Path):
        self._by_key: dict[tuple[str, str], tuple[float, float]] = {}
        with path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                name = (row.get("city_name") or "").strip() or row.get("city_key", "")
                try:
                    lat, lon = float(row["lat"]), float(row["lon"])
                except (KeyError, TypeError, ValueError):
                    continue
                self._by_key[(row["state"].upper(), normalize_city(name))] = (lat, lon)

    def get(self, state: str, city: str) -> tuple[float, float] | None:
        return self._by_key.get((state.upper(), normalize_city(city)))

    def add(self, state: str, city: str, lat: float, lon: float) -> None:
        self._by_key[(state.upper(), normalize_city(city))] = (lat, lon)


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

def match_station(
    *,
    name: str,
    address: str,
    city: str,
    state: str,
    city_centroid: tuple[float, float],
    poi_index: GridIndex,
    junction_index: JunctionIndex | None,
) -> Match | None:
    lat, lon = city_centroid
    station_name = normalize_name(name)
    station_brand = detect_brand(name)
    chain_like = is_chain_like(name, station_brand)
    street_address = parse_street(address)
    candidates = list(poi_index.near(lat, lon, MAX_POI_MILES))
    if not candidates:
        return None

    # 1) Exact street address (rare in this dataset).
    if street_address is not None:
        house, street = street_address
        best = None
        for poi, distance in candidates:
            if distance > MAX_ADDRESS_MILES or not poi.housenumber or not poi.street:
                continue
            house_number = re.sub(r"\D", "", poi.housenumber) or "0"
            if str(int(house_number)) != house:
                continue
            score = name_similarity(street, poi.street_key)
            if score < ADDRESS_SIMILARITY:
                continue
            match = Match(poi.lat, poi.lon, "osm_address", poi.name or poi.street, distance)
            if best is None or (score, -distance) > (best[0], -best[1].distance_miles):
                best = (score, match)
        if best is not None:
            return best[1]

    # 2) Highway exit.  The OPIS address usually names an exit.
    exit_ref = parse_exit(address)
    exit_point = None
    if exit_ref and junction_index is not None:
        junctions = list(junction_index.matching_exit(exit_ref, lat, lon))
        distinct = {(round(j.lat, 3), round(j.lon, 3)) for j, _ in junctions}
        if len(distinct) == 1 and junctions:
            exit_point = (junctions[0][0].lat, junctions[0][0].lon)
        require_name = len(distinct) > 1
        best = None
        for junction, _ in junctions:
            for poi, distance in poi_index.near(
                junction.lat, junction.lon, MAX_EXIT_MILES
            ):
                if distance > MAX_EXIT_MILES:
                    continue
                name_score = name_similarity(station_name, poi.name_key)
                brand_match = bool(station_brand and poi.brand_key == station_brand)
                if require_name:
                    if name_score < NAME_SIMILARITY:
                        continue
                elif not (brand_match or name_score >= NAME_SIMILARITY):
                    continue
                score = 1.0 if name_score >= NAME_SIMILARITY else 0.9
                match = Match(
                    poi.lat, poi.lon, "osm_exit", poi.name or poi.brand, distance
                )
                if best is None or (score, -distance) > (best[0], -best[1].distance_miles):
                    best = (score, match)
        if best is not None:
            return best[1]

    # 3) Distinctive station name (skip pure chain names).
    if not chain_like and station_name:
        best = None
        for poi, distance in candidates:
            if distance > MAX_NAME_MILES:
                continue
            score = name_similarity(station_name, poi.name_key)
            if score < NAME_SIMILARITY:
                continue
            match = Match(poi.lat, poi.lon, "osm_name", poi.name or poi.brand, distance)
            if best is None or (score, -distance) > (best[0], -best[1].distance_miles):
                best = (score, match)
        if best is not None:
            return best[1]

    # 4) Same brand, nearest to the exit or city center.
    if station_brand:
        centers = []
        if exit_point is not None:
            centers.append(exit_point)
        centers.append(city_centroid)
        seen = set()
        for center in centers:
            if center in seen:
                continue
            seen.add(center)
            limit = MAX_BRAND_MILES if exit_point is not None else MAX_BRAND_NO_EXIT_MILES
            best = None
            for poi, distance in poi_index.near(center[0], center[1], limit):
                if poi.brand_key != station_brand:
                    continue
                if best is None or distance < best.distance_miles:
                    best = Match(
                        poi.lat, poi.lon, "osm_brand", poi.name or poi.brand, distance
                    )
            if best is not None:
                return best

    return None


# ---------------------------------------------------------------------------
# Django command
# ---------------------------------------------------------------------------

class Command(BaseCommand):
    help = "Geocode stations offline from OSM fuel POIs, junctions, and city centroids."

    def add_arguments(self, parser):
        parser.add_argument(
            "--pois",
            type=Path,
            default=settings.BASE_DIR / "data" / "osm" / "fuel_pois.csv",
        )
        parser.add_argument(
            "--junctions",
            type=Path,
            default=settings.BASE_DIR / "data" / "osm" / "junctions.csv",
        )
        parser.add_argument(
            "--centroids",
            type=Path,
            default=settings.BASE_DIR / "data" / "us_city_centroids.csv",
        )
        parser.add_argument(
            "--export",
            type=Path,
            default=settings.BASE_DIR / "data" / "stations_geocoded.csv",
        )
        parser.add_argument("--report", type=Path, default=None)
        parser.add_argument("--limit", type=int, default=0)
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        pois_path = Path(options["pois"])
        junctions_path = Path(options["junctions"])
        centroids_path = Path(options["centroids"])
        export_path = Path(options["export"])

        if not pois_path.exists():
            raise CommandError(f"OSM fuel POI file not found: {pois_path}")
        if not centroids_path.exists():
            raise CommandError(f"City centroid file not found: {centroids_path}")

        poi_index = GridIndex(load_fuel_pois(pois_path))
        junction_index = None
        if junctions_path.exists():
            junction_index = JunctionIndex(load_junctions(junctions_path))

        city_index = CityCentroidIndex(centroids_path)
        self.city_points: dict[str, list[tuple[float, float]]] = defaultdict(list)
        for poi in poi_index.items:
            if poi.city:
                self.city_points[poi.city_key].append((poi.lat, poi.lon))

        self.stdout.write(
            f"Loaded {len(poi_index.items)} fuel POIs"
            + (
                f" and {len(junction_index.items)} junctions"
                if junction_index is not None
                else " (no junctions)"
            )
        )

        queryset = Station.objects.all()
        if not options["force"]:
            queryset = queryset.filter(lat__isnull=True)
        stations = list(queryset.order_by("state", "city", "name"))
        if options["limit"]:
            stations = stations[: options["limit"]]

        if not stations:
            self.stdout.write("No stations need geocoding.")
            if not options["dry_run"]:
                self._export(export_path)
            return

        now = timezone.now()
        stats: Counter[str] = Counter()
        report_rows = []
        total = len(stations)

        for index, station in enumerate(stations, 1):
            centroid = city_index.get(station.state, station.city)
            if centroid is None:
                centroid = self._centroid_from_pois(station)
                if centroid is not None:
                    city_index.add(station.state, station.city, *centroid)

            match = None
            if centroid is not None:
                match = match_station(
                    name=station.name,
                    address=station.address,
                    city=station.city,
                    state=station.state,
                    city_centroid=centroid,
                    poi_index=poi_index,
                    junction_index=junction_index,
                )
                if match is not None and not valid_point(
                    match.lat, match.lon, station.state, centroid
                ):
                    match = None

            if match is None and centroid is not None:
                match = Match(
                    centroid[0],
                    centroid[1],
                    "city_centroid",
                    f"{station.city}, {station.state}",
                    0.0,
                )

            if match is None:
                quality = Station.GeocodeQuality.FAILED.value
                lat = lon = None
                label = ""
                distance = ""
            else:
                quality = match.quality
                lat, lon = match.lat, match.lon
                label = match.label
                distance = round(match.distance_miles, 2)

            stats[quality] += 1
            report_rows.append(
                [
                    station.opis_id,
                    station.name,
                    station.address,
                    station.city,
                    station.state,
                    quality,
                    "" if lat is None else lat,
                    "" if lon is None else lon,
                    label,
                    distance,
                ]
            )

            if not options["dry_run"]:
                Station.objects.filter(pk=station.pk).update(
                    lat=lat,
                    lon=lon,
                    geocode_quality=quality,
                    geocoded_at=now,
                )

            if index % 100 == 0 or index == total:
                summary = " ".join(f"{key}={value}" for key, value in sorted(stats.items()))
                self.stdout.write(f"  {index}/{total} {summary}")

        if not options["dry_run"]:
            self._export(export_path)
            self.stdout.write(f"Exported {export_path}")

        if options["report"]:
            self._write_report(Path(options["report"]), report_rows)
            self.stdout.write(f"Wrote report {options['report']}")

        self.stdout.write(self.style.SUCCESS(f"Done: {dict(stats)}"))

    def _centroid_from_pois(self, station: Station) -> tuple[float, float] | None:
        key = normalize_city(station.city)
        points = [
            point
            for point in self.city_points.get(key, ())
            if inside_state(point[0], point[1], station.state)
        ]
        if not points:
            return None
        return (
            sum(point[0] for point in points) / len(points),
            sum(point[1] for point in points) / len(points),
        )

    def _export(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        stations = list(Station.objects.order_by("state", "city", "name"))
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "OPIS Truckstop ID",
                    "Truckstop Name",
                    "Address",
                    "City",
                    "State",
                    "Retail Price",
                    "lat",
                    "lon",
                    "geocode_quality",
                    "geocoded_at",
                ]
            )
            for station in stations:
                writer.writerow(
                    [
                        station.opis_id,
                        station.name,
                        station.address,
                        station.city,
                        station.state,
                        station.price,
                        "" if station.lat is None else station.lat,
                        "" if station.lon is None else station.lon,
                        station.geocode_quality,
                        ""
                        if station.geocoded_at is None
                        else station.geocoded_at.isoformat(),
                    ]
                )

    def _write_report(self, path: Path, rows: list[list]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "opis_id",
                    "name",
                    "address",
                    "city",
                    "state",
                    "quality",
                    "lat",
                    "lon",
                    "label",
                    "distance_miles",
                ]
            )
            writer.writerows(rows)