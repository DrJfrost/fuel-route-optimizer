import httpx
import pytest

from apps.common import http as http_module
from apps.common.exceptions import UpstreamUnavailable
from apps.common.http import ExternalCallLog, get_http_client, record_external_call, set_http_client
from apps.places.services import nominatim as nominatim_module
from apps.places.services.nominatim import NominatimClient
from apps.routing.clients.osrm import NoRouteFound, OSRMClient
from core.geo import LatLon
from tests.conftest import ROUTE_POINTS, osrm_payload

START, FINISH = LatLon(38.0, -100.0), LatLon(38.0, -88.0)
OSRM_URLS = ["https://osrm.test", "https://osrm-fallback.test"]


# --- OSRM ----------------------------------------------------------------------------------------
def test_osrm_success_parses_route_and_sends_lon_lat(upstream):
    upstream.on("osrm.test", osrm_payload(ROUTE_POINTS, duration_s=36000))
    with ExternalCallLog() as calls:
        route = OSRMClient(OSRM_URLS).route(START, FINISH)
    assert route.source == "https://osrm.test"
    assert route.duration_s == 36000
    assert route.distance_m > 1_000_000
    (request,) = upstream.requests
    assert request.url.path == "/route/v1/driving/-100.000000,38.000000;-88.000000,38.000000"
    assert request.url.params["geometries"] == "polyline6"
    assert request.url.params["overview"] == "full"
    assert request.headers["user-agent"].startswith("fuel-route-optimizer/")
    assert calls.count("routing") == 1


def test_osrm_no_route_is_final_and_skips_fallback(upstream):
    upstream.on("osrm.test", httpx.Response(400, json={"code": "NoRoute", "message": "Impossible route"}))
    with pytest.raises(NoRouteFound) as excinfo:
        OSRMClient(OSRM_URLS).route(START, FINISH)
    assert excinfo.value.details["routing_code"] == "NoRoute"
    assert upstream.count() == 1


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(502, text="Bad gateway"),
        httpx.Response(200, text="not json"),
        httpx.Response(429, json={"code": "TooBig"}),
        httpx.Response(200, json={"code": "Ok", "routes": []}),
    ],
)
def test_osrm_falls_back_to_secondary_server(upstream, failure):
    upstream.on("osrm.test", failure)
    upstream.on("osrm-fallback.test", osrm_payload(ROUTE_POINTS))
    with ExternalCallLog() as calls:
        route = OSRMClient(OSRM_URLS).route(START, FINISH)
    assert route.source == "https://osrm-fallback.test"
    assert calls.count("routing") == 2


def test_osrm_network_errors_fall_back_then_give_up(upstream):
    def boom(request):
        raise httpx.ConnectError("connection refused", request=request)

    upstream.on("osrm.test", boom)
    upstream.on("osrm-fallback.test", httpx.Response(503, json={"code": "Error"}))
    with pytest.raises(UpstreamUnavailable) as excinfo:
        OSRMClient(OSRM_URLS).route(START, FINISH)
    assert excinfo.value.status_code == 503
    assert len(excinfo.value.details["attempts"]) == 2


def test_osrm_requires_a_base_url():
    with pytest.raises(ValueError, match="base URL"):
        OSRMClient([])


# --- Nominatim -----------------------------------------------------------------------------------
NOMINATIM = "https://nominatim.test"


def test_nominatim_search_restricts_to_usa(upstream):
    upstream.on("nominatim.test", httpx.Response(200, json=[{"lat": "38.89", "lon": "-77.03", "display_name": "WH"}]))
    with ExternalCallLog() as calls:
        result = NominatimClient(NOMINATIM).search("1600 Pennsylvania Ave")
    assert (result.latitude, result.longitude, result.display_name) == (38.89, -77.03, "WH")
    params = upstream.requests[0].url.params
    assert (params["countrycodes"], params["format"], params["limit"]) == ("us", "jsonv2", "1")
    assert calls.count("geocoding") == 1


def test_nominatim_no_results(upstream):
    upstream.on("nominatim.test", httpx.Response(200, json=[]))
    assert NominatimClient(NOMINATIM).search("nowhere") is None


@pytest.mark.parametrize(
    "response",
    [httpx.Response(500, text="oops"), httpx.Response(200, text="<html>"), httpx.Response(200, json=[{"lat": "x"}])],
)
def test_nominatim_failures_raise_upstream_unavailable(upstream, response):
    upstream.on("nominatim.test", response)
    with pytest.raises(UpstreamUnavailable):
        NominatimClient(NOMINATIM).search("x")


def test_nominatim_transport_error(upstream):
    def boom(request):
        raise httpx.ReadTimeout("slow", request=request)

    upstream.on("nominatim.test", boom)
    with pytest.raises(UpstreamUnavailable, match="geocoding service is unavailable"):
        NominatimClient(NOMINATIM).search("x")


def test_nominatim_spaces_requests_per_usage_policy(upstream, monkeypatch):
    upstream.on("nominatim.test", httpx.Response(200, json=[]))
    monkeypatch.setattr(NominatimClient, "min_interval_seconds", 1.0)
    sleeps = []
    clock = iter([100.0, 100.0, 100.2, 100.2]).__next__
    monkeypatch.setattr(nominatim_module.time, "monotonic", clock)
    monkeypatch.setattr(nominatim_module.time, "sleep", sleeps.append)
    monkeypatch.setattr(nominatim_module, "_last_request_at", 0.0)
    client = NominatimClient(NOMINATIM)
    client.search("a")
    client.search("b")
    assert sleeps == [pytest.approx(0.8)]


# --- Shared HTTP plumbing ------------------------------------------------------------------------
def test_external_call_log_scopes_and_counts():
    record_external_call("routing", "ignored-outside-a-log")
    with ExternalCallLog() as outer:
        record_external_call("routing", "a")
        with ExternalCallLog() as inner:
            record_external_call("geocoding", "b")
        record_external_call("geocoding", "c")
    assert (outer.count(), outer.count("routing"), outer.count("geocoding")) == (2, 1, 1)
    assert inner.calls == [("geocoding", "b")]


def test_shared_client_is_created_lazily_once():
    set_http_client(None)
    client = get_http_client()
    try:
        assert get_http_client() is client
        assert isinstance(http_module._client, httpx.Client)
    finally:
        client.close()
        set_http_client(None)
