"""Import the OPIS fuel price CSV into ``FuelStation`` rows, geocoded offline via ``Place``."""

from __future__ import annotations

import csv
import hashlib
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.db import transaction

from apps.common.datasets import file_sha256, is_current, record_import
from apps.common.models import DataImport
from apps.places.models import Place
from apps.stations.index import invalidate_station_index
from apps.stations.models import FuelStation
from core.text import compact_key, country_of_region, place_key

logger = logging.getLogger(__name__)

DATASET = "fuel_stations"
COLUMNS = {
    "id": "OPIS Truckstop ID",
    "name": "Truckstop Name",
    "address": "Address",
    "city": "City",
    "region": "State",
    "rack": "Rack ID",
    "price": "Retail Price",
}


@dataclass(frozen=True, slots=True)
class _Row:
    opis_id: int
    name: str
    address: str
    city: str
    region: str
    rack_id: int | None
    price: Decimal


@dataclass
class StationsLoadResult:
    rows_read: int = 0
    invalid_rows: int = 0
    stations: int = 0
    geocoded: int = 0
    unmatched: list[str] = field(default_factory=list)
    unchanged: bool = False


class _Gazetteer:
    """In-memory (key, region) -> Place lookup, largest population first."""

    def __init__(self) -> None:
        self.exact: dict[tuple[str, str], tuple[float, float, str]] = {}
        self.compact: dict[tuple[str, str], tuple[float, float, str]] = {}
        rows = Place.objects.order_by("-population", "id").values_list(
            "search_key", "compact_key", "region", "latitude", "longitude", "name"
        )
        for search, compact, region, lat, lon, name in rows.iterator(chunk_size=10_000):
            value = (lat, lon, f"{name}, {region}")
            self.exact.setdefault((search, region), value)
            self.compact.setdefault((compact, region), value)

    def locate(self, city: str, region: str) -> tuple[float, float, str] | None:
        return self.exact.get((place_key(city), region)) or self.compact.get((compact_key(city), region))


def _parse(raw: dict[str, str]) -> _Row:
    price = Decimal(raw[COLUMNS["price"]].strip())
    if not price.is_finite() or price <= 0:
        raise ValueError("price must be positive")
    rack = raw[COLUMNS["rack"]].strip()
    return _Row(
        opis_id=int(raw[COLUMNS["id"]]),
        name=" ".join(raw[COLUMNS["name"]].split()),
        address=" ".join(raw[COLUMNS["address"]].split()),
        city=" ".join(raw[COLUMNS["city"]].split()),
        region=raw[COLUMNS["region"]].strip().upper(),
        rack_id=int(rack) if rack else None,
        price=price,
    )


def _fingerprint(path: Path) -> str:
    """Station coordinates depend on the gazetteer too, so include its version."""
    places = DataImport.objects.filter(dataset="places").values_list("sha256", flat=True).first() or "none"
    return hashlib.sha256(f"{file_sha256(path)}:{places}".encode()).hexdigest()


def load_fuel_stations(path: Path, *, force: bool = False) -> StationsLoadResult:
    fingerprint = _fingerprint(path)
    result = StationsLoadResult()
    if not force and is_current(DATASET, fingerprint):
        result.stations = FuelStation.objects.count()
        result.unchanged = True
        return result

    grouped: dict[int, list[_Row]] = defaultdict(list)
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = set(COLUMNS.values()) - set(reader.fieldnames or [])
        if missing:
            msg = f"{path} is missing columns: {', '.join(sorted(missing))}"
            raise ValueError(msg)
        for raw in reader:
            result.rows_read += 1
            try:
                row = _parse(raw)
            except (ValueError, InvalidOperation, TypeError, AttributeError):
                result.invalid_rows += 1
                logger.warning("Skipping malformed fuel price row: %r", raw)
                continue
            grouped[row.opis_id].append(row)

    gazetteer = _Gazetteer()
    unmatched: set[str] = set()
    stations: list[FuelStation] = []
    for opis_id, rows in grouped.items():
        best = min(rows, key=lambda r: r.price)
        country = country_of_region(best.region)
        location = gazetteer.locate(best.city, best.region) if country else None
        if location is None:
            unmatched.add(f"{best.city}, {best.region}")
            continue
        lat, lon, label = location
        stations.append(
            FuelStation(
                opis_id=opis_id,
                name=best.name,
                address=best.address,
                city=best.city,
                region=best.region,
                country=country,
                rack_id=best.rack_id,
                retail_price=best.price,
                price_samples=len(rows),
                latitude=lat,
                longitude=lon,
                geocoded_to=label,
            )
        )

    result.stations = result.geocoded = len(stations)
    result.unmatched = sorted(unmatched)
    if unmatched:
        logger.warning("%d station cities could not be geocoded: %s", len(unmatched), ", ".join(result.unmatched))

    with transaction.atomic():
        FuelStation.objects.all().delete()
        FuelStation.objects.bulk_create(stations, batch_size=2000)
        record_import(
            DATASET,
            source=path,
            sha256=fingerprint,
            row_count=len(stations),
            stats={
                "rows_read": result.rows_read,
                "invalid_rows": result.invalid_rows,
                "unique_stations": len(grouped),
                "unmatched_cities": result.unmatched,
            },
        )
        transaction.on_commit(invalidate_station_index)
    return result
