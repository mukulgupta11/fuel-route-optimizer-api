import csv
import hashlib
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from routes.models import FuelStation
from routes.services import decimal_from_price


REQUIRED_COLUMNS = {
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
}


class Command(BaseCommand):
    help = "Import fuel prices from the assessment CSV into the local database."

    def add_arguments(self, parser):
        parser.add_argument(
            "csv_path",
            nargs="?",
            default=settings.FUEL_CSV_PATH,
            help="Path to fuel-prices-for-be-assessment.csv.",
        )
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Delete existing fuel stations before importing.",
        )

    def handle(self, *args, **options):
        csv_path = Path(options["csv_path"])
        if not csv_path.exists():
            raise CommandError(f"CSV file not found: {csv_path}")

        created = 0
        updated = 0
        with csv_path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
            if missing:
                raise CommandError(f"CSV is missing required columns: {', '.join(sorted(missing))}")

            with transaction.atomic():
                if options["clear"]:
                    FuelStation.objects.all().delete()

                for row in reader:
                    station_data = _station_data(row)
                    _, was_created = FuelStation.objects.update_or_create(
                        external_key=station_data.pop("external_key"),
                        defaults=station_data,
                    )
                    if was_created:
                        created += 1
                    else:
                        updated += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Imported fuel prices from {csv_path}: {created} created, {updated} updated."
            )
        )


def _station_data(row):
    values = {
        "opis_id": row["OPIS Truckstop ID"].strip(),
        "name": row["Truckstop Name"].strip(),
        "address": row["Address"].strip(),
        "city": row["City"].strip(),
        "state": row["State"].strip().upper(),
        "rack_id": row["Rack ID"].strip(),
        "retail_price": decimal_from_price(row["Retail Price"].strip()),
    }
    key_parts = [
        values["opis_id"],
        values["name"],
        values["address"],
        values["city"],
        values["state"],
        values["rack_id"],
    ]
    values["external_key"] = hashlib.sha256(
        "|".join(part.upper() for part in key_parts).encode("utf-8")
    ).hexdigest()[:32]
    return values
