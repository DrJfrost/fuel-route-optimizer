from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandParser

from apps.places.loader import load_places


class Command(BaseCommand):
    help = "Load the offline gazetteer (GeoNames subset) used to geocode stations and user input."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--file", type=Path, default=settings.PLACES_CSV, help="places CSV (.csv or .csv.gz)")
        parser.add_argument("--force", action="store_true", help="reload even if the file is unchanged")

    def handle(self, *args: object, **options: object) -> None:
        path = Path(str(options["file"]))  # call_command() may pass a plain string
        if not path.is_file():
            self.stderr.write(self.style.ERROR(f"File not found: {path}"))
            raise SystemExit(1)
        result = load_places(path, force=bool(options["force"]))
        if result.unchanged:
            self.stdout.write(f"Places unchanged ({result.loaded} rows); use --force to reload.")
        else:
            self.stdout.write(self.style.SUCCESS(f"Loaded {result.loaded} places ({result.skipped_rows} skipped)."))
