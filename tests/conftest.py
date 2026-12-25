"""Shared fixtures.

Every test runs with a fake upstream (``httpx.MockTransport``): any HTTP request to a host the
test did not register fails loudly, so the suite can never silently hit the real OSRM or
Nominatim servers. Tests also get a clean cache and a fresh station index.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import httpx
import numpy as np
import pytest
from django.core.cache import cache

from apps.common.http import build_http_client, set_http_client
from apps.places.models import Place
from apps.places.services.nominatim import NominatimClient
from apps.stations.index import invalidate_station_index
from apps.stations.models import FuelStation
from core import polyline
from core.geo import METERS_PER_MILE
from core.geometry import cumulative_miles
from core.text import compact_key, place_key

Handler = Callable[[httpx.Request], httpx.Response]


class FakeUpstream:
    """Dispatches requests by host to registered handlers and records every request."""

    def __init__(self) -> None:
        self.handlers: dict[str, Handler] = {}
        self.requests: list[httpx.Request] = []

    def on(self, host: str, handler: Handler | httpx.Response | dict[str, Any]) -> None:
        if isinstance(handler, httpx.Response):
            response = handler
            self.handlers[host] = lambda request: response
        elif isinstance(handler, dict):
            payload = handler
            self.handlers[host] = lambda request: httpx.Response(200, json=payload)
        else:
            self.handlers[host] = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        handler = self.handlers.get(request.url.host)
        if handler is None:
            msg = f"Unexpected upstream request in test: {request.method} {request.url}"
            raise AssertionError(msg)
        return handler(request)

    def count(self, host: str | None = None) -> int:
        return sum(1 for r in self.requests if host is None or r.url.host == host)


@pytest.fixture(autouse=True)
def upstream(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeUpstream]:
    fake = FakeUpstream()
    set_http_client(build_http_client(transport=httpx.MockTransport(fake)))
    monkeypatch.setattr(NominatimClient, "min_interval_seconds", 0.0)
    yield fake
    set_http_client(None)


@pytest.fixture(autouse=True)
def _isolated_state() -> Iterator[None]:
    cache.clear()
    invalidate_station_index()
    yield
    cache.clear()
    invalidate_station_index()


# --- Builders ------------------------------------------------------------------------------------
def make_place(name: str, region: str, lat: float, lon: float, *, population: int = 0, **extra: Any) -> Place:
    country = extra.pop("country", "CA" if region in {"ON", "BC", "QC", "AB"} else "US")
    return Place.objects.create(
        name=name,
        search_key=place_key(name),
        compact_key=compact_key(name),
        region=region,
        country=country,
        latitude=lat,
        longitude=lon,
        population=population,
        **extra,
    )


def make_station(opis_id: int, lat: float, lon: float, price: str, **extra: Any) -> FuelStation:
    defaults = {
        "name": f"STATION {opis_id}",
        "address": "I-70, EXIT 1",
        "city": "Somewhere",
        "region": "KS",
        "country": "US",
        "rack_id": 1,
        "geocoded_to": "Somewhere, KS",
    }
    return FuelStation.objects.create(
        opis_id=opis_id, latitude=lat, longitude=lon, retail_price=price, **(defaults | extra)
    )


def osrm_payload(points: list[tuple[float, float]], *, road_factor: float = 1.0, duration_s: float | None = None):
    """A realistic OSRM ``/route`` response for the given (lat, lon) path."""
    miles = float(cumulative_miles(np.array(points))[-1]) * road_factor
    return {
        "code": "Ok",
        "routes": [
            {
                "geometry": polyline.encode(points, precision=6),
                "distance": miles * METERS_PER_MILE,
                "duration": duration_s if duration_s is not None else miles / 60 * 3600,
                "legs": [],
            }
        ],
        "waypoints": [],
    }


# --- A small synthetic world along the 38th parallel (Kansas -> Illinois, ~650 road miles) ------
WEST = (38.0, -100.0)
EAST = (38.0, -88.0)
ROUTE_POINTS = [(38.0, -100.0 + i * 0.25) for i in range(49)]


@pytest.fixture
def world(db: Any) -> dict[str, Any]:
    """Gazetteer + stations for planner/API tests: a 650-mile trip that needs one fuel stop."""
    places = {
        "west": make_place("Westville", "KS", *WEST, population=5000),
        "east": make_place("Eastburg", "IL", *EAST, population=8000),
        "toronto": make_place("Toronto", "ON", 43.65, -79.38, population=2_700_000),
    }
    stations = {
        # Every ~100 miles; the 2.79 station near mile 440 is the obvious choice.
        "mile_110": make_station(1, 38.0, -98.0, "3.39000000", city="Ellis"),
        "mile_220": make_station(2, 38.01, -96.0, "3.19000000", city="Emporia"),
        "mile_330": make_station(3, 38.0, -94.0, "3.29000000", city="Butler", region="MO"),
        "mile_440": make_station(4, 37.99, -92.0, "2.79000000", city="Rolla", region="MO"),
        "mile_550": make_station(5, 38.0, -90.0, "3.09000000", city="Saint Louis", region="MO"),
        "far_away": make_station(6, 45.0, -93.0, "1.99000000", city="Elsewhere", region="MN"),
    }
    return {"places": places, "stations": stations}


@pytest.fixture
def osrm_ok(upstream: FakeUpstream) -> dict[str, Any]:
    payload = osrm_payload(ROUTE_POINTS, road_factor=1.05)
    upstream.on("osrm.test", payload)
    return payload
