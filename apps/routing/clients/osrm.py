"""Client for the OSRM HTTP API (``/route/v1``).

Defaults to the public OSRM demo server, with the FOSSGIS-hosted OSRM instance as a fallback;
both are free and keyless. One successful request returns the full route geometry, distance
and duration, which is everything the planner needs.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

import httpx
from rest_framework import status

from apps.common.exceptions import ServiceError, UpstreamUnavailable
from apps.common.http import get_http_client, record_external_call
from core.geo import LatLon

logger = logging.getLogger(__name__)

_NO_ROUTE_CODES = {"NoRoute", "NoSegment"}


class NoRouteFound(ServiceError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    code = "no_route"


@dataclass(frozen=True, slots=True)
class OSRMRoute:
    distance_m: float
    duration_s: float
    geometry: str  # encoded polyline, precision 6
    source: str


class OSRMClient:
    def __init__(self, base_urls: Sequence[str], http: httpx.Client | None = None, profile: str = "driving") -> None:
        if not base_urls:
            msg = "At least one OSRM base URL is required"
            raise ValueError(msg)
        self.base_urls = [url.rstrip("/") for url in base_urls]
        self.profile = profile
        self._http = http

    @property
    def http(self) -> httpx.Client:
        return self._http or get_http_client()

    def route(self, start: LatLon, finish: LatLon) -> OSRMRoute:
        coordinates = f"{start.lon:.6f},{start.lat:.6f};{finish.lon:.6f},{finish.lat:.6f}"
        params = {"overview": "full", "geometries": "polyline6", "steps": "false", "alternatives": "false"}
        failures: list[str] = []
        for base_url in self.base_urls:
            url = f"{base_url}/route/v1/{self.profile}/{coordinates}"
            record_external_call("routing", url)
            try:
                response = self.http.get(url, params=params)
                body = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                failures.append(f"{base_url}: {type(exc).__name__}")
                logger.warning("OSRM request to %s failed: %s", base_url, exc)
                continue

            code = body.get("code") if isinstance(body, dict) else None
            if code == "Ok" and body.get("routes"):
                best = body["routes"][0]
                return OSRMRoute(
                    distance_m=float(best["distance"]),
                    duration_s=float(best["duration"]),
                    geometry=str(best["geometry"]),
                    source=base_url,
                )
            if code in _NO_ROUTE_CODES:
                msg = "No drivable route exists between these locations."
                raise NoRouteFound(msg, details={"routing_code": code, "routing_message": body.get("message", "")})
            failures.append(f"{base_url}: HTTP {response.status_code} {code or ''}".strip())
            logger.warning("OSRM %s returned HTTP %s code=%s", base_url, response.status_code, code)

        msg = "The routing service is temporarily unavailable. Please retry shortly."
        raise UpstreamUnavailable(msg, details={"service": "routing", "attempts": failures})
