"""Spherical-earth helpers.

Distances use a spherical Earth (mean radius). Over the scales involved here (a few miles of
corridor, a few thousand miles of route) the error versus an ellipsoid is well below the
uncertainty of city-level station coordinates.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

EARTH_RADIUS_MILES = 3958.7613
METERS_PER_MILE = 1609.344
MILES_PER_DEGREE_LAT = 69.0545  # 2 * pi * R / 360


@dataclass(frozen=True, slots=True)
class LatLon:
    """A WGS84 coordinate in decimal degrees."""

    lat: float
    lon: float

    def __post_init__(self) -> None:
        if not (-90.0 <= self.lat <= 90.0) or not (-180.0 <= self.lon <= 180.0):
            msg = f"Coordinate out of range: ({self.lat}, {self.lon})"
            raise ValueError(msg)


def to_unit_vectors(lat: ArrayLike, lon: ArrayLike) -> NDArray[np.float64]:
    """Convert degrees to 3D unit vectors (n, 3) so Euclidean chords approximate arc length."""
    phi = np.radians(np.asarray(lat, dtype=np.float64))
    lam = np.radians(np.asarray(lon, dtype=np.float64))
    cos_phi = np.cos(phi)
    return np.column_stack((cos_phi * np.cos(lam), cos_phi * np.sin(lam), np.sin(phi)))


def haversine_miles(lat1: ArrayLike, lon1: ArrayLike, lat2: ArrayLike, lon2: ArrayLike) -> NDArray[np.float64]:
    """Great-circle distance in miles (vectorised, broadcasts like numpy)."""
    p1, l1, p2, l2 = (np.radians(np.asarray(v, dtype=np.float64)) for v in (lat1, lon1, lat2, lon2))
    h = np.sin((p2 - p1) / 2.0) ** 2 + np.cos(p1) * np.cos(p2) * np.sin((l2 - l1) / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(np.clip(h, 0.0, 1.0)))


def miles_to_chord(miles: float) -> float:
    """Arc length on the surface (miles) -> straight chord length on the unit sphere."""
    return float(2.0 * np.sin(miles / (2.0 * EARTH_RADIUS_MILES)))


def chord_to_miles(chord: ArrayLike) -> NDArray[np.float64]:
    """Chord length on the unit sphere -> arc length in miles (inverse of :func:`miles_to_chord`)."""
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.clip(np.asarray(chord, dtype=np.float64) / 2.0, 0.0, 1.0))
