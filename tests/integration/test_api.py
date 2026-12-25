from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework.throttling import AnonRateThrottle

from apps.routing.serializers import RoutePlanResponseSerializer
from apps.routing.views import RoutePlanView
from apps.stations.models import FuelStation

pytestmark = pytest.mark.django_db
URL = "/api/v1/route/"
TRIP = {"start": "Westville, KS", "finish": "Eastburg, IL"}


@pytest.fixture
def api():
    return APIClient()


def test_get_returns_full_plan(api, world, osrm_ok):
    response = api.get(URL, TRIP)
    assert response.status_code == 200
    body = response.json()

    assert body["start"] == {
        "query": "Westville, KS",
        "label": "Westville, KS",
        "latitude": 38.0,
        "longitude": -100.0,
        "source": "gazetteer",
    }
    assert body["vehicle"] == {"range_miles": 500.0, "mpg": 10.0, "tank_gallons": 50.0}
    assert body["options"] == {"start_fuel": 1.0, "stop_penalty": 10.0, "corridor_miles": 5.0, "reserve_miles": 0.0}
    assert body["summary"]["fuel_burned_value"] > body["summary"]["total_fuel_cost"]  # starting tank included
    assert "starting tank included" in body["summary"]["note"]
    (stop,) = body["fuel_stops"]
    assert stop["station"]["city"] == "Rolla"
    assert stop["price_per_gallon"] == 2.79
    assert body["summary"]["total_fuel_cost"] == stop["cost"]
    assert body["summary"]["stops"] == 1
    assert body["meta"]["external_api_calls"] == {"routing": 1, "geocoding": 0, "total": 1}
    assert body["meta"]["route_cached"] is False

    kinds = [f["properties"]["kind"] for f in body["map"]["geojson"]["features"]]
    assert kinds == ["route", "start", "finish", "fuel_stop"]
    line = body["map"]["geojson"]["features"][0]["geometry"]
    assert line["type"] == "LineString"
    assert line["coordinates"][0] == [-100.0, 38.0]  # GeoJSON is [lon, lat]
    assert body["route"]["points"] == len(line["coordinates"])


def test_response_matches_documented_schema(api, world, osrm_ok, settings):
    settings.ALLOWED_HOSTS = ["fuel.example.com"]  # "testserver" is not a valid URL host
    body = api.get(URL, TRIP, HTTP_HOST="fuel.example.com").json()
    assert body["map"]["url"].startswith("http://fuel.example.com/api/v1/route/map/?")
    serializer = RoutePlanResponseSerializer(data=body)
    assert serializer.is_valid(), serializer.errors


def test_post_json_body_and_custom_options(api, world, osrm_ok):
    response = api.post(URL, {**TRIP, "stop_penalty": 0, "corridor_miles": 0.5}, format="json")
    assert response.status_code == 200
    body = response.json()
    assert [s["station"]["city"] for s in body["fuel_stops"]] == ["Butler", "Saint Louis"]
    query = parse_qs(urlparse(body["map"]["url"]).query)
    assert query == {"start": ["Westville, KS"], "finish": ["Eastburg, IL"], "stop_penalty": ["0.0"],
                     "corridor_miles": ["0.5"]}  # fmt: skip


def test_repeat_request_is_served_from_cache(api, world, osrm_ok, upstream):
    api.get(URL, TRIP)
    body = api.get(URL, TRIP).json()
    assert body["meta"]["route_cached"] is True
    assert body["meta"]["external_api_calls"]["total"] == 0
    assert upstream.count() == 1


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"finish": "Eastburg, IL"}, "start"),
        ({**TRIP, "start_fuel": 1.5}, "start_fuel"),
        ({**TRIP, "corridor_miles": 100}, "corridor_miles"),
        ({**TRIP, "stop_penalty": -1}, "stop_penalty"),
        ({**TRIP, "start": "x" * 201}, "start"),
    ],
)
def test_invalid_parameters_return_400_envelope(api, db, params, field):
    response = api.get(URL, params)
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert field in error["details"]


def test_unknown_location_returns_422(api, world, upstream):
    upstream.on("nominatim.test", httpx.Response(200, json=[]))
    response = api.get(URL, {"start": "Atlantis", "finish": "Eastburg, IL"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "location_not_found"


def test_location_outside_usa_returns_422(api, world):
    response = api.get(URL, {"start": "Toronto, ON", "finish": "Eastburg, IL"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "location_outside_usa"


def test_no_route_returns_422(api, world, upstream):
    upstream.on("osrm.test", httpx.Response(400, json={"code": "NoRoute", "message": "Impossible route"}))
    response = api.get(URL, TRIP)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "no_route"


def test_infeasible_fuel_plan_returns_422_with_gap(api, world, osrm_ok):
    response = api.get(URL, {**TRIP, "start_fuel": 0.05})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "no_feasible_fuel_plan"
    assert error["details"]["gap_start_mile"] == 0


def test_routing_outage_returns_503(api, world, upstream):
    upstream.on("osrm.test", httpx.Response(500))
    upstream.on("osrm-fallback.test", httpx.Response(500))
    response = api.get(URL, TRIP)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "upstream_unavailable"


def test_missing_station_data_returns_503(api, world, osrm_ok):
    FuelStation.objects.all().delete()
    response = api.get(URL, TRIP)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "station_data_not_loaded"


def test_rate_limiting_uses_error_envelope(api, world, osrm_ok, monkeypatch):
    class TwoPerMinute(AnonRateThrottle):
        rate = "2/min"

    monkeypatch.setattr(RoutePlanView, "throttle_classes", [TwoPerMinute])
    statuses = [api.get(URL, TRIP).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]
    error = api.get(URL, TRIP).json()["error"]
    assert error["code"] == "throttled"
    assert error["details"]["wait_seconds"] > 0


# --- Map page ------------------------------------------------------------------------------------
MAP = reverse("route-map")


def test_map_without_parameters_shows_the_form(client, db):
    response = client.get(MAP)
    assert response.status_code == 200
    html = response.content.decode()
    assert 'name="start"' in html
    assert response.context["plan"] is None
    csp = response.headers["Content-Security-Policy"]
    assert "script-src 'self' 'nonce-" in csp
    assert "frame-ancestors 'none'" in csp


def test_map_renders_plan_without_extra_routing_calls(client, api, world, osrm_ok, upstream):
    api_body = api.get(URL, TRIP).json()
    response = client.get(urlparse(api_body["map"]["url"]).path + "?" + urlparse(api_body["map"]["url"]).query)
    assert response.status_code == 200
    html = response.content.decode()
    assert "STATION 4" in html
    assert 'id="plan-data"' in html
    assert response.context["plan"]["meta"]["route_cached"] is True
    assert upstream.count() == 1  # the API call only


def test_map_reports_validation_and_service_errors(client, world, upstream):
    bad = client.get(MAP, {"start": "Westville, KS", "finish": "Eastburg, IL", "start_fuel": 7})
    assert bad.status_code == 400
    assert "valid start and finish" in bad.content.decode()

    upstream.on("nominatim.test", httpx.Response(200, json=[]))
    missing = client.get(MAP, {"start": "Atlantis", "finish": "Eastburg, IL"})
    assert missing.status_code == 422
    assert "Could not find" in missing.content.decode()


def test_root_redirects_to_map(client):
    response = client.get("/")
    assert response.status_code == 302
    assert response.headers["Location"] == MAP


def test_large_responses_are_gzip_compressed(client, world, osrm_ok):
    response = client.get(URL, TRIP, HTTP_ACCEPT_ENCODING="gzip")
    assert response.status_code == 200
    assert response.headers["Content-Encoding"] == "gzip"


def test_spoofed_forwarded_for_does_not_bypass_rate_limit(api, world, osrm_ok, monkeypatch):
    class TwoPerMinute(AnonRateThrottle):
        rate = "2/min"

    monkeypatch.setattr(RoutePlanView, "throttle_classes", [TwoPerMinute])
    statuses = [api.get(URL, TRIP, HTTP_X_FORWARDED_FOR=f"10.0.0.{i}").status_code for i in range(3)]
    assert statuses == [200, 200, 429]


def test_map_page_is_rate_limited_too(client, world, osrm_ok, monkeypatch):
    from apps.routing.views import RouteMapView

    class OnePerMinute(AnonRateThrottle):
        rate = "1/min"

    monkeypatch.setattr(RouteMapView, "throttle_classes", [OnePerMinute])
    assert client.get(MAP, TRIP).status_code == 200
    blocked = client.get(MAP, TRIP)
    assert blocked.status_code == 429
    assert "Too many requests" in blocked.content.decode()


def test_reserve_keeps_a_safety_margin(api, world, osrm_ok):
    body = api.get(URL, {**TRIP, "reserve_miles": 30}).json()
    assert body["options"]["reserve_miles"] == 30.0
    for stop in body["fuel_stops"]:
        assert stop["fuel_on_arrival_gallons"] >= 3.0 - 1e-9
    assert body["summary"]["end_fuel_gallons"] >= 3.0 - 1e-9


def test_reserve_must_be_less_than_start_fuel(api, db):
    response = api.get(URL, {**TRIP, "start_fuel": 0.1, "reserve_miles": 60})
    assert response.status_code == 400
    assert "reserve_miles" in response.json()["error"]["details"]


def test_no_stop_trip_explains_zero_cost(api, world, upstream):
    from tests.conftest import ROUTE_POINTS, make_place, osrm_payload

    make_place("Midway", "KS", 38.0, -97.75)
    upstream.on("osrm.test", osrm_payload(ROUTE_POINTS[:10]))
    summary = api.get(URL, {"start": "Westville, KS", "finish": "Midway, KS"}).json()["summary"]
    assert summary["total_fuel_cost"] == 0
    assert summary["fuel_burned_value"] > 0  # priced at the median corridor price
    assert summary["note"].startswith("No fuel stop needed")


def test_map_form_keeps_advanced_options(client, world, osrm_ok):
    html = client.get(MAP, {**TRIP, "stop_penalty": "0"}).content.decode()
    assert '<input type="hidden" name="stop_penalty" value="0">' in html


def test_openapi_documents_money_as_numbers(client):
    schema = client.get("/api/schema/", HTTP_ACCEPT="application/json").json()
    cost = schema["components"]["schemas"]["Summary"]["properties"]["total_fuel_cost"]
    assert cost["type"] == "number"


def test_map_page_sends_origin_referrer_for_osm_tiles(client, db):
    response = client.get(MAP)
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert 'referrerPolicy: "strict-origin-when-cross-origin"' in response.content.decode()
