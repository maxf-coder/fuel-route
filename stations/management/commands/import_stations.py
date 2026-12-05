from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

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


def clean_text(series: pd.Series) -> pd.Series:
    """Collapse whitespace and trim, including non-breaking junk from Excel."""
    return series.str.replace(r"\s+", " ", regex=True).str.strip()


def to_decimal(value: float) -> Decimal:
    try:
        return Decimal(str(value)).quantize(Decimal("0.00001"))
    except InvalidOperation as exc:
        raise CommandError(f"Invalid price: {value!r}") from exc


class Command(BaseCommand):
    help = "Import US fuel stations from the OPIS CSV, one row per station ID."

    def add_arguments(self, parser):
        parser.add_argument(
            "--path",
            type=Path,
            default=settings.BASE_DIR / "data" / "fuel-prices-for-be-assessment.csv",
        )
        parser.add_argument("--batch-size", type=int, default=500)

    def handle(self, *args, **options):
        path: Path = options["path"]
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

        # Duplicate rule: keep the lowest price per station ID; ties keep the first row.
        df = (
            df.sort_values(["OPIS Truckstop ID", "price_num"], kind="stable")
            .drop_duplicates(subset="OPIS Truckstop ID", keep="first")
            .reset_index(drop=True)
        )

        station_df = df.rename(
            columns={
                "OPIS Truckstop ID": "opis_id",
                "Truckstop Name": "name",
                "Address": "address",
                "City": "city",
                "State": "state",
            }
        )[["opis_id", "name", "address", "city", "state", "price_num"]]

        now = timezone.now()
        stations = [
            Station(
                opis_id=row.opis_id,
                name=row.name,
                address=row.address,
                city=row.city,
                state=row.state,
                price=to_decimal(row.price_num),
                updated_at=now,
            )
            for row in station_df.itertuples(index=False)
        ]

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
                    update_fields=[
                        "name",
                        "address",
                        "city",
                        "state",
                        "price",
                        "updated_at",
                    ],
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"Read {total_rows} rows; dropped {canadian_rows} Canadian rows, "
                f"{invalid_price_rows} invalid prices, {invalid_rows} empty rows; "
                f"kept {len(stations)} unique US stations. "
                f"Created {created}, updated {updated}."
            )
        )