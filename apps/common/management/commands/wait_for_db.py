import time

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import OperationalError, connections


class Command(BaseCommand):
    help = "Block until the database accepts connections (used by the container entrypoint)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--timeout", type=float, default=60.0, help="seconds to keep trying")
        parser.add_argument("--interval", type=float, default=1.0, help="seconds between attempts")
        parser.add_argument("--database", default="default")

    def handle(self, *args: object, **options: object) -> None:
        connection = connections[str(options["database"])]
        timeout, interval = float(options["timeout"]), float(options["interval"])  # type: ignore[arg-type]
        deadline = time.monotonic() + timeout
        while True:
            try:
                connection.ensure_connection()
            except OperationalError as exc:  # only "not reachable yet" is retried; config errors surface now
                if time.monotonic() >= deadline:
                    msg = f"Database still unavailable after {timeout:g}s: {exc}"
                    raise CommandError(msg) from exc
                self.stdout.write(f"Waiting for the database: {str(exc).strip().splitlines()[0]}")
                time.sleep(interval)
            else:
                self.stdout.write(self.style.SUCCESS("Database is available."))
                return
