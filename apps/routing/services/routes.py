"""Fetch a route once, simplify it once, cache the result.

The full OSRM geometry for a cross-country trip is ~35k points; a 50 m Ramer-Douglas-Peucker
simplification keeps ~2.6k of them, which is visually identical on a map, accurate enough
for a miles-wide fuel corridor, and ~15x smaller to cache and to return to clients.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from django.conf import settings
from django.core.cache import cache
from numpy.typing import NDArray

from apps.routing.clients.osrm import OSRMClient
from core import polyline
from core.geo import METERS_PER_MILE, LatLon
from core.geometry import simplify

CACHE_VERSION = "v1"


@dataclass(frozen=True, slots=True)
class RouteGeometry:
    points: NDArray[np.float64]  # simplified (lat, lon)
    encoded: str  # Google polyline (precision 5) of ``points``
    distance_miles: float
    duration_seconds: float
    source: str
    cached: bool


def _cache_key(start: LatLon, finish: LatLon) -> str:
    # 5 decimals (~1 m): the same geocoded inputs always map to the same key.
    return f"route:{CACHE_VERSION}:{start.lat:.5f},{start.lon:.5f}:{finish.lat:.5f},{finish.lon:.5f}"


def get_route(start: LatLon, finish: LatLon) -> RouteGeometry:
    key = _cache_key(start, finish)
    hit = cache.get(key)
    if hit is not None:
        return RouteGeometry(
            points=polyline.decode(hit["encoded"], precision=5),
            encoded=hit["encoded"],
            distance_miles=hit["distance_miles"],
            duration_seconds=hit["duration_seconds"],
            source=hit["source"],
            cached=True,
        )

    route = OSRMClient(settings.OSRM_BASE_URLS).route(start, finish)
    full = polyline.decode(route.geometry, precision=6)
    if len(full) == 0:
        full = np.array([[start.lat, start.lon], [finish.lat, finish.lon]])
    points = simplify(full, settings.ROUTE_SIMPLIFY_TOLERANCE_M)
    encoded = polyline.encode(points, precision=5)
    value = {
        "encoded": encoded,
        "distance_miles": route.distance_m / METERS_PER_MILE,
        "duration_seconds": route.duration_s,
        "source": route.source,
    }
    cache.set(key, value, settings.ROUTE_CACHE_TTL_SECONDS)
    return RouteGeometry(points=polyline.decode(encoded, precision=5), cached=False, **value)
