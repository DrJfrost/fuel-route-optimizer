"""Process-local, read-only snapshot of all stations as numpy arrays.

Matching a route against ~6.7k stations is a vectorised KD-tree query, so the planner needs
coordinates and prices as arrays rather than model instances. The snapshot is built once per
worker process (~20 ms) and rebuilt only when the fuel data import changes: the import's
fingerprint + timestamp is the version, read with one indexed query per request (~0.2 ms), so
every process sees a re-import immediately. Stations are identified by their stable OPIS id,
not the primary key, which changes when the data is reloaded.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
from django.conf import settings
from numpy.typing import NDArray

from apps.common.models import DataImport
from core.geo import to_unit_vectors

_lock = threading.Lock()
_snapshot: StationIndex | None = None


@dataclass(frozen=True, slots=True)
class StationIndex:
    version: str
    opis_ids: NDArray[np.int64]
    latitude: NDArray[np.float64]
    longitude: NDArray[np.float64]
    xyz: NDArray[np.float64]
    price: NDArray[np.float64]

    def __len__(self) -> int:
        return int(self.opis_ids.size)


def _current_version() -> str:
    record = DataImport.objects.filter(dataset="fuel_stations").values_list("sha256", "imported_at").first()
    return f"{record[0]}:{record[1].timestamp()}" if record else "empty"


def _build(version: str) -> StationIndex:
    from apps.stations.models import FuelStation  # noqa: PLC0415 - avoid import cycle at app load

    stations = FuelStation.objects.order_by("opis_id")
    if not settings.ALLOW_CANADIAN_STATIONS:
        # Trips start and end in the USA; a station across the border (Windsor, ON next to
        # Detroit) would mean an international crossing for a few cents.
        stations = stations.filter(country="US")
    rows = list(stations.values_list("opis_id", "latitude", "longitude", "retail_price"))
    ids = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
    lat = np.fromiter((r[1] for r in rows), dtype=np.float64, count=len(rows))
    lon = np.fromiter((r[2] for r in rows), dtype=np.float64, count=len(rows))
    price = np.fromiter((float(r[3]) for r in rows), dtype=np.float64, count=len(rows))
    xyz = to_unit_vectors(lat, lon) if rows else np.empty((0, 3), dtype=np.float64)
    return StationIndex(version=version, opis_ids=ids, latitude=lat, longitude=lon, xyz=xyz, price=price)


def get_station_index() -> StationIndex:
    global _snapshot  # noqa: PLW0603 - per-process immutable snapshot
    version = _current_version()
    snapshot = _snapshot
    if snapshot is not None and snapshot.version == version:
        return snapshot
    with _lock:
        if _snapshot is None or _snapshot.version != version:
            _snapshot = _build(version)
        return _snapshot


def invalidate_station_index() -> None:
    """Drop this process's snapshot (other processes notice the new import version themselves)."""
    global _snapshot  # noqa: PLW0603
    with _lock:
        _snapshot = None
