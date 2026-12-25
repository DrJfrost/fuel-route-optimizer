"""Find the fuel stations that lie within a corridor around a route."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree

from core.geo import MILES_PER_DEGREE_LAT, chord_to_miles, miles_to_chord, to_unit_vectors
from core.geometry import densify

SAMPLE_SPACING_MILES = 0.5


@dataclass(frozen=True, slots=True)
class CorridorMatch:
    """Stations near the route, sorted by distance along the route.

    ``station_rows`` index into the arrays the caller passed in; ``mile_markers`` is the
    distance from the start of the route to the point nearest each station, and
    ``offsets_miles`` the straight-line distance from that point to the station.
    """

    station_rows: NDArray[np.int64]
    mile_markers: NDArray[np.float64]
    offsets_miles: NDArray[np.float64]

    def __len__(self) -> int:
        return int(self.station_rows.size)


def match_stations(
    route_points: NDArray[np.float64],
    route_miles: float,
    station_lat: NDArray[np.float64],
    station_lon: NDArray[np.float64],
    corridor_miles: float,
    *,
    station_xyz: NDArray[np.float64] | None = None,
) -> CorridorMatch:
    """Return the stations within ``corridor_miles`` of the route polyline.

    The route is densified to ``SAMPLE_SPACING_MILES`` and indexed with a KD-tree on unit
    vectors; each candidate station is then a single nearest-neighbour query bounded by the
    corridor width. Mile markers are rescaled so the last point equals ``route_miles`` (the
    routing engine's road distance), which keeps the optimizer consistent with the trip length.
    """
    empty = CorridorMatch(np.empty(0, np.int64), np.empty(0, np.float64), np.empty(0, np.float64))
    if len(route_points) == 0 or station_lat.size == 0:
        return empty

    dense, dense_cum = densify(route_points, SAMPLE_SPACING_MILES)
    if dense_cum[-1] > 0:
        dense_cum = dense_cum * (route_miles / dense_cum[-1])

    # Cheap bounding-box prefilter before touching the KD-tree.
    margin_lat = corridor_miles / MILES_PER_DEGREE_LAT
    max_abs_lat = min(89.0, float(np.abs(dense[:, 0]).max()) + margin_lat)
    margin_lon = corridor_miles / (MILES_PER_DEGREE_LAT * np.cos(np.radians(max_abs_lat)))
    lat_lo, lon_lo = dense.min(axis=0)
    lat_hi, lon_hi = dense.max(axis=0)
    in_box = (
        (station_lat >= lat_lo - margin_lat)
        & (station_lat <= lat_hi + margin_lat)
        & (station_lon >= lon_lo - margin_lon)
        & (station_lon <= lon_hi + margin_lon)
    )
    rows = np.flatnonzero(in_box)
    if rows.size == 0:
        return empty

    xyz = station_xyz[rows] if station_xyz is not None else to_unit_vectors(station_lat[rows], station_lon[rows])
    tree = cKDTree(to_unit_vectors(dense[:, 0], dense[:, 1]))
    chord, nearest = tree.query(xyz, k=1, distance_upper_bound=miles_to_chord(corridor_miles))
    hit = np.isfinite(chord)
    if not hit.any():
        return empty

    rows, chord, nearest = rows[hit], chord[hit], nearest[hit]
    markers = dense_cum[nearest]
    order = np.lexsort((rows, markers))  # by mile marker, ties broken deterministically
    return CorridorMatch(
        station_rows=rows[order].astype(np.int64),
        mile_markers=markers[order],
        offsets_miles=chord_to_miles(chord[order]),
    )
