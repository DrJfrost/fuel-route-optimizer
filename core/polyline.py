"""Vectorised codec for Google's Encoded Polyline Algorithm Format.

OSRM returns route geometry as ``polyline6`` (1e-6 precision). A cross-country route is
~160 kB of text / ~35k points; a pure-Python decoder needs ~15 ms for that, this numpy one ~1 ms.

Reference: https://developers.google.com/maps/documentation/utilities/polylinealgorithm
"""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray

_MAX_CHUNKS_PER_VALUE = 7  # 35 bits: enough for |delta| up to 360 deg at precision 6


def decode(encoded: str, precision: int = 5) -> NDArray[np.float64]:
    """Decode a polyline string into an ``(n, 2)`` array of ``(lat, lon)`` degrees."""
    if not encoded:
        return np.empty((0, 2), dtype=np.float64)
    try:
        raw = np.frombuffer(encoded.encode("ascii"), dtype=np.uint8)
    except UnicodeEncodeError as exc:
        msg = "Polyline contains non-ASCII characters"
        raise ValueError(msg) from exc
    chunks = raw.astype(np.int64) - 63
    if chunks.min() < 0 or chunks.max() > 63:
        msg = "Polyline contains characters outside the valid range"
        raise ValueError(msg)

    is_last = chunks < 0x20  # continuation bit (0x20) cleared -> last chunk of a value
    if not is_last[-1]:
        msg = "Polyline is truncated"
        raise ValueError(msg)

    starts = np.flatnonzero(np.concatenate(([True], is_last[:-1])))
    value_of_chunk = np.cumsum(np.concatenate(([0], is_last[:-1].astype(np.int64))))
    offset_in_value = np.arange(chunks.size) - starts[value_of_chunk]
    if offset_in_value.max() >= _MAX_CHUNKS_PER_VALUE:
        msg = "Polyline value is too long"
        raise ValueError(msg)

    contributions = (chunks & 0x1F) << (5 * offset_in_value)
    values = np.add.reduceat(contributions, starts)
    deltas = np.where(values & 1, ~(values >> 1), values >> 1)
    if deltas.size % 2:
        msg = "Polyline has an odd number of values"
        raise ValueError(msg)
    return np.cumsum(deltas.reshape(-1, 2), axis=0) / float(10**precision)


def encode(points: ArrayLike, precision: int = 5) -> str:
    """Encode ``(lat, lon)`` pairs (any ``(n, 2)`` array-like) into a polyline string."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    if pts.size == 0:
        return ""
    scaled = np.rint(pts * 10**precision).astype(np.int64)
    deltas = np.diff(scaled, axis=0, prepend=np.zeros((1, 2), dtype=np.int64)).ravel()
    values = np.where(deltas < 0, ~(deltas << 1), deltas << 1)

    shifts = 5 * np.arange(_MAX_CHUNKS_PER_VALUE, dtype=np.int64)
    remaining = values[:, None] >> shifts[None, :]  # (n_values, max_chunks)
    present = remaining > 0
    present[:, 0] = True  # every value emits at least one chunk
    has_more = np.zeros_like(present)
    has_more[:, :-1] = remaining[:, 1:] > 0
    chars = ((remaining & 0x1F) | np.where(has_more, 0x20, 0)) + 63
    return chars[present].astype(np.uint8).tobytes().decode("ascii")
