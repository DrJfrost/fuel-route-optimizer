"""Load the offline gazetteer (``data/places.csv.gz``) into the ``Place`` table."""

from __future__ import annotations

import csv
import gzip
import logging
from dataclasses import dataclass
from pathlib import Path

from django.db import transaction

from apps.common.datasets import file_sha256, is_current, record_import
from apps.places.models import Place
from core.text import compact_key, place_key

logger = logging.getLogger(__name__)

DATASET = "places"
REQUIRED_COLUMNS = {"geoname_id", "name", "region", "country", "latitude", "longitude", "population"}


@dataclass(frozen=True, slots=True)
class PlacesLoadResult:
    loaded: int
    skipped_rows: int
    unchanged: bool


def load_places(path: Path, *, force: bool = False, batch_size: int = 5000) -> PlacesLoadResult:
    sha256 = file_sha256(path)
    if not force and is_current(DATASET, sha256):
        return PlacesLoadResult(loaded=Place.objects.count(), skipped_rows=0, unchanged=True)

    opener = gzip.open if path.suffix == ".gz" else open
    places: list[Place] = []
    skipped = 0
    with opener(path, "rt", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
        if missing:
            msg = f"{path} is missing columns: {', '.join(sorted(missing))}"
            raise ValueError(msg)
        for row in reader:
            try:
                name = row["name"].strip()
                key = place_key(name)
                if not key:
                    raise ValueError("empty name")  # noqa: TRY301
                places.append(
                    Place(
                        geoname_id=int(row["geoname_id"]) if row["geoname_id"] else None,
                        name=name,
                        search_key=key,
                        compact_key=compact_key(name),
                        region=row["region"].strip().upper(),
                        country=row["country"].strip().upper(),
                        latitude=float(row["latitude"]),
                        longitude=float(row["longitude"]),
                        population=int(row["population"] or 0),
                        feature_code=(row.get("feature_code") or "").strip(),
                        alias_of=(row.get("alias_of") or "").strip(),
                    )
                )
            except (KeyError, ValueError):
                skipped += 1
                logger.warning("Skipping malformed place row: %r", row)

    with transaction.atomic():
        Place.objects.all().delete()
        Place.objects.bulk_create(places, batch_size=batch_size)
        record_import(DATASET, source=path, sha256=sha256, row_count=len(places), stats={"skipped_rows": skipped})
    return PlacesLoadResult(loaded=len(places), skipped_rows=skipped, unchanged=False)
