from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandParser

from apps.places.models import Place
from apps.stations.loader import load_fuel_stations


class Command(BaseCommand):
    help = "Import the OPIS fuel price CSV (deduplicated, lowest price per station, geocoded offline)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--file", type=Path, default=settings.FUEL_PRICES_CSV, help="fuel price CSV")
        parser.add_argument("--force", action="store_true", help="reload even if nothing changed")

    def handle(self, *args: object, **options: object) -> None:
        path = Path(str(options["file"]))  # call_command() may pass a plain string
        if not path.is_file():
            self.stderr.write(self.style.ERROR(f"File not found: {path}"))
            raise SystemExit(1)
        if not Place.objects.exists():
            self.stderr.write(self.style.ERROR("The gazetteer is empty: run `manage.py load_places` first."))
            raise SystemExit(1)

        result = load_fuel_stations(path, force=bool(options["force"]))
        if result.unchanged:
            self.stdout.write(f"Fuel stations unchanged ({result.stations} stations); use --force to reload.")
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {result.stations} stations from {result.rows_read} rows "
                f"({result.invalid_rows} invalid, {len(result.unmatched)} cities not geocoded)."
            )
        )
        for city in result.unmatched:
            self.stdout.write(self.style.WARNING(f"  not geocoded: {city}"))
