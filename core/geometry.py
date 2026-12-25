"""Polyline geometry: simplification, cumulative distance and densification."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

from core.geo import haversine_miles

METERS_PER_DEGREE_LAT = 111_320.0


def simplify(points: NDArray[np.float64], tolerance_m: float) -> NDArray[np.float64]:
    """Ramer-Douglas-Peucker simplification of ``(lat, lon)`` points.

    Works in a local equirectangular projection (longitude scaled by ``cos(mean latitude)``),
    which is accurate enough for a tolerance of tens of metres. Iterative (no recursion limit)
    and vectorised per segment. Endpoints are always kept.
    """
    n = len(points)
    if n <= 2 or tolerance_m <= 0:
        return points.copy()

    lon_scale = np.cos(np.radians(points[:, 0].mean()))
    xy = np.column_stack((points[:, 1] * lon_scale, points[:, 0]))
    tolerance = tolerance_m / METERS_PER_DEGREE_LAT

    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        start, end = stack.pop()
        if end - start < 2:
            continue
        a, b = xy[start], xy[end]
        inner = xy[start + 1 : end]
        ab = b - a
        length = float(np.hypot(ab[0], ab[1]))
        if length == 0.0:
            dist = np.hypot(inner[:, 0] - a[0], inner[:, 1] - a[1])
        else:
            dist = np.abs(ab[0] * (inner[:, 1] - a[1]) - ab[1] * (inner[:, 0] - a[0])) / length
        idx = int(np.argmax(dist))
        if dist[idx] > tolerance:
            split = start + 1 + idx
            keep[split] = True
            stack.append((start, split))
            stack.append((split, end))
    return points[keep]


def cumulative_miles(points: NDArray[np.float64]) -> NDArray[np.float64]:
    """Distance from the first point to every point along the polyline, in miles."""
    if len(points) == 0:
        return np.empty(0, dtype=np.float64)
    seg = haversine_miles(points[:-1, 0], points[:-1, 1], points[1:, 0], points[1:, 1])
    return np.concatenate(([0.0], np.cumsum(seg)))


def densify(points: NDArray[np.float64], max_spacing_miles: float) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Insert points so consecutive vertices are at most ``max_spacing_miles`` apart.

    Returns ``(dense_points, dense_cumulative_miles)``. Long straight highway segments in a
    simplified line can be tens of miles long; densifying guarantees that "distance to the
    nearest vertex" is within ``max_spacing_miles / 2`` of the true distance to the line.
    """
    if max_spacing_miles <= 0:
        msg = "max_spacing_miles must be positive"
        raise ValueError(msg)
    if len(points) < 2:
        return points.copy(), cumulative_miles(points)

    cum = cumulative_miles(points)
    seg_len = np.diff(cum)
    pieces = np.maximum(1, np.ceil(seg_len / max_spacing_miles).astype(np.int64))

    seg_index = np.repeat(np.arange(len(seg_len)), pieces)
    first_of_segment = np.repeat(np.cumsum(pieces) - pieces, pieces)
    fraction = (np.arange(seg_index.size) - first_of_segment) / pieces[seg_index]

    start = points[seg_index]
    delta = points[seg_index + 1] - start
    dense = np.vstack((start + delta * fraction[:, None], points[-1:]))
    dense_cum = np.concatenate((cum[seg_index] + seg_len[seg_index] * fraction, cum[-1:]))
    return dense, dense_cum
