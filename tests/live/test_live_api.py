"""End-to-end against the real public OSRM server. Opt in with ``RUN_LIVE_TESTS=1``.

RUN_LIVE_TESTS=1 uv run pytest tests/live -o addopts="" -v
"""

import os

import pytest
from django.conf import settings as django_settings
from rest_framework.test import APIClient

from apps.common.http import set_http_client
from apps.places.loader import load_places
from apps.stations.loader import load_fuel_stations

pytestmark = [
    pytest.mark.live,
    pytest.mark.django_db,
    pytest.mark.skipif(os.environ.get("RUN_LIVE_TESTS") != "1", reason="set RUN_LIVE_TESTS=1 to hit real APIs"),
]


@pytest.fixture
def real_upstream(settings):
    settings.OSRM_BASE_URLS = ["https://router.project-osrm.org", "https://routing.openstreetmap.de/routed-car"]
    settings.NOMINATIM_BASE_URL = "https://nominatim.openstreetmap.org"
    set_http_client(None)  # drop the MockTransport client installed by conftest
    load_places(django_settings.PLACES_CSV)
    load_fuel_stations(django_settings.FUEL_PRICES_CSV)


def test_new_york_to_los_angeles(real_upstream):
    client = APIClient()
    body = client.get("/api/v1/route/", {"start": "New York, NY", "finish": "Los Angeles, CA"}).json()
    assert 2700 < body["route"]["distance_miles"] < 2900
    assert 5 <= body["summary"]["stops"] <= 8
    assert 600 < body["summary"]["total_fuel_cost"] < 900
    assert body["meta"]["external_api_calls"]["routing"] == 1
    assert body["meta"]["external_api_calls"]["geocoding"] == 0

    again = client.get("/api/v1/route/", {"start": "New York, NY", "finish": "Los Angeles, CA"}).json()
    assert again["meta"]["external_api_calls"]["total"] == 0
