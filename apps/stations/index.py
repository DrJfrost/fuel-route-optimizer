"""Process-local, read-only snapshot of all stations as numpy arrays.

Matching a route against ~6.7k stations is a vectorised KD-tree query, so the planner needs
coordinates and prices as arrays rather than model instances. The snapshot is built once per
worker process (~20 ms) and rebuilt only when the fuel data import changes: the import's
fingerprint is the version, looked up through the shared cache (one cheap GET per request).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
from django.core.cache import cache
from numpy.typing import NDArray

from apps.common.models import DataImport
from core.geo import to_unit_vectors

VERSION_CACHE_KEY = "stations:index-version"
VERSION_CACHE_TTL = 60

_lock = threading.Lock()
_snapshot: StationIndex | None = None


@dataclass(frozen=True, slots=True)
class StationIndex:
    version: str
    ids: NDArray[np.int64]
    latitude: NDArray[np.float64]
    longitude: NDArray[np.float64]
    xyz: NDArray[np.float64]
    price: NDArray[np.float64]

    def __len__(self) -> int:
        return int(self.ids.size)


def _current_version() -> str:
    def from_db() -> str:
        record = DataImport.objects.filter(dataset="fuel_stations").values_list("sha256", "imported_at").first()
        return f"{record[0]}:{record[1].timestamp()}" if record else "empty"

    return cache.get_or_set(VERSION_CACHE_KEY, from_db, VERSION_CACHE_TTL)


def _build(version: str) -> StationIndex:
    from apps.stations.models import FuelStation  # noqa: PLC0415 - avoid import cycle at app load

    rows = list(FuelStation.objects.order_by("id").values_list("id", "latitude", "longitude", "retail_price"))
    ids = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
    lat = np.fromiter((r[1] for r in rows), dtype=np.float64, count=len(rows))
    lon = np.fromiter((r[2] for r in rows), dtype=np.float64, count=len(rows))
    price = np.fromiter((float(r[3]) for r in rows), dtype=np.float64, count=len(rows))
    xyz = to_unit_vectors(lat, lon) if rows else np.empty((0, 3), dtype=np.float64)
    return StationIndex(version=version, ids=ids, latitude=lat, longitude=lon, xyz=xyz, price=price)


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
    """Called after an import commits: forces every process to rebuild on its next request."""
    global _snapshot  # noqa: PLW0603
    cache.delete(VERSION_CACHE_KEY)
    with _lock:
        _snapshot = None
