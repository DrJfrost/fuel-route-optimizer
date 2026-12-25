"""Minimal client for the OpenStreetMap Nominatim search API (fallback geocoder).

Only used for free-form input that the offline gazetteer cannot resolve (street addresses,
ZIP codes, landmarks). Results are cached by the caller, and requests are spaced at least one
second apart per process, per the public instance's usage policy:
https://operations.osmfoundation.org/policies/nominatim/
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import httpx

from apps.common.exceptions import UpstreamUnavailable
from apps.common.http import get_http_client, record_external_call

_rate_lock = threading.Lock()
_last_request_at = 0.0


@dataclass(frozen=True, slots=True)
class NominatimResult:
    latitude: float
    longitude: float
    display_name: str


class NominatimClient:
    min_interval_seconds = 1.0

    def __init__(self, base_url: str, http: httpx.Client | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._http = http

    @property
    def http(self) -> httpx.Client:
        return self._http or get_http_client()

    def search(self, query: str) -> NominatimResult | None:
        url = f"{self.base_url}/search"
        self._respect_rate_limit()
        record_external_call("geocoding", url)
        try:
            response = self.http.get(
                url, params={"q": query, "format": "jsonv2", "countrycodes": "us", "limit": 1, "addressdetails": 0}
            )
        except httpx.HTTPError as exc:
            msg = "The geocoding service is unavailable, try a 'City, ST' location instead."
            raise UpstreamUnavailable(msg, details={"service": "geocoding"}) from exc
        if response.status_code != httpx.codes.OK:
            msg = f"The geocoding service returned HTTP {response.status_code}."
            raise UpstreamUnavailable(msg, details={"service": "geocoding"})
        try:
            results = response.json()
            if not results:
                return None
            best = results[0]
            return NominatimResult(float(best["lat"]), float(best["lon"]), str(best.get("display_name", query)))
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            msg = "The geocoding service returned an unexpected response."
            raise UpstreamUnavailable(msg, details={"service": "geocoding"}) from exc

    def _respect_rate_limit(self) -> None:
        global _last_request_at  # noqa: PLW0603 - process-wide politeness limiter
        with _rate_lock:
            wait = self.min_interval_seconds - (time.monotonic() - _last_request_at)
            if wait > 0:
                time.sleep(wait)
            _last_request_at = time.monotonic()
