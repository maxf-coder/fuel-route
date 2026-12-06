from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from stations.models import Station

CANADIAN_PROVINCES = {
    "AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT",
}

REQUIRED_COLUMNS = {
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Retail Price",
}

TEXT_COLUMNS = ("Truckstop Name", "Address", "City")
GEOCODE_COLUMNS = ("lat", "lon", "geocode_quality", "geocoded_at")


def clean_text(series: pd.Series) -> pd.Series:
    return series.str.replace(r"\s+", " ", regex=True).str.strip()


def to_decimal(value: float) -> Decimal:
    try:
        return Decimal(str(value)).quantize(Decimal("0.00001"))
    except InvalidOperation as exc:
        raise CommandError(f"Invalid price: {value!r}") from exc


def default_csv_path() -> Path:
    geocoded = settings.BASE_DIR / "data" / "stations_geocoded.csv"
    if geocoded.exists():
        return geocoded
    return settings.BASE_DIR / "data" / "fuel-prices-for-be-assessment.csv"


class Command(BaseCommand):
    help = "Import US fuel stations from the OPIS CSV, one row per station ID."

    def add_arguments(self, parser):
        parser.add_argument("--path", type=Path, default=None)
        parser.add_argument("--batch-size", type=int, default=500)

    def handle(self, *args, **options):
        path: Path = options["path"] or default_csv_path()
        batch_size: int = options["batch_size"]

        if not path.exists():
            raise CommandError(f"CSV not found: {path}")

        df = pd.read_csv(
            path,
            dtype=str,
            keep_default_na=False,
            encoding="utf-8-sig",
        )
        df.columns = df.columns.str.strip()

        missing = REQUIRED_COLUMNS - set(df.columns)
        if missing:
            raise CommandError(f"CSV is missing columns: {sorted(missing)}")

        total_rows = len(df)
        has_geocodes = all(column in df.columns for column in GEOCODE_COLUMNS)

        for column in TEXT_COLUMNS:
            df[column] = clean_text(df[column])
        df["OPIS Truckstop ID"] = df["OPIS Truckstop ID"].str.strip()
        df["State"] = df["State"].str.strip().str.upper()

        canadian_mask = df["State"].isin(CANADIAN_PROVINCES)
        canadian_rows = int(canadian_mask.sum())
        df = df[~canadian_mask].copy()

        df["price_num"] = pd.to_numeric(
            df["Retail Price"].str.strip(), errors="coerce"
        )
        invalid_price_mask = df["price_num"].isna() | (df["price_num"] <= 0)
        invalid_price_rows = int(invalid_price_mask.sum())
        df = df[~invalid_price_mask].copy()

        invalid_rows_mask = (
            (df["OPIS Truckstop ID"] == "")
            | (df["Truckstop Name"] == "")
            | (df["City"] == "")
            | (df["State"] == "")
        )
        invalid_rows = int(invalid_rows_mask.sum())
        df = df[~invalid_rows_mask].copy()

        df = (
            df.sort_values(["OPIS Truckstop ID", "price_num"], kind="stable")
            .drop_duplicates(subset="OPIS Truckstop ID", keep="first")
            .reset_index(drop=True)
        )

        columns = ["opis_id", "name", "address", "city", "state", "price_num"]
        if has_geocodes:
            columns.extend(GEOCODE_COLUMNS)

        station_df = df.rename(
            columns={
                "OPIS Truckstop ID": "opis_id",
                "Truckstop Name": "name",
                "Address": "address",
                "City": "city",
                "State": "state",
            }
        )[columns]

        if has_geocodes:
            station_df["lat"] = pd.to_numeric(station_df["lat"], errors="coerce")
            station_df["lon"] = pd.to_numeric(station_df["lon"], errors="coerce")

        now = timezone.now()
        stations = []
        for row in station_df.itertuples(index=False):
            data = {
                "opis_id": row.opis_id,
                "name": row.name,
                "address": row.address,
                "city": row.city,
                "state": row.state,
                "price": to_decimal(row.price_num),
                "updated_at": now,
            }
            if has_geocodes:
                data["lat"] = None if pd.isna(row.lat) else float(row.lat)
                data["lon"] = None if pd.isna(row.lon) else float(row.lon)
                data["geocode_quality"] = (
                    "" if pd.isna(row.geocode_quality) else str(row.geocode_quality)
                )
                data["geocoded_at"] = (
                    parse_datetime(row.geocoded_at) if row.geocoded_at else None
                )
            stations.append(Station(**data))

        update_fields = ["name", "address", "city", "state", "price", "updated_at"]
        if has_geocodes:
            update_fields.extend(GEOCODE_COLUMNS)

        existing_ids = set(Station.objects.values_list("opis_id", flat=True))
        incoming_ids = {station.opis_id for station in stations}
        created = len(incoming_ids - existing_ids)
        updated = len(incoming_ids & existing_ids)

        if stations:
            with transaction.atomic():
                Station.objects.bulk_create(
                    stations,
                    batch_size=batch_size,
                    update_conflicts=True,
                    unique_fields=["opis_id"],
                    update_fields=update_fields,
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"Read {total_rows} rows; dropped {canadian_rows} Canadian rows, "
                f"{invalid_price_rows} invalid prices, {invalid_rows} empty rows; "
                f"kept {len(stations)} unique US stations. "
                f"Created {created}, updated {updated}."
            )
        )