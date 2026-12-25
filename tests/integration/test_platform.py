"""Health, OpenAPI docs, admin, error envelope and migrations."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.db import DatabaseError
from django.http import Http404
from rest_framework import exceptions

from apps.common.exceptions import ServiceError, api_exception_handler
from apps.stations.models import FuelStation
from tests.conftest import make_station

pytestmark = pytest.mark.django_db


def test_health_is_degraded_until_data_is_loaded(client):
    response = client.get("/api/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "degraded", "database": "ok", "cache": "ok", "stations": 0, "places": 0}


def test_health_ok_with_data(client):
    make_station(1, 38.0, -100.0, "3.0")
    assert client.get("/api/health/").json()["status"] == "ok"


def test_health_reports_database_failure(client, monkeypatch):
    def broken(*args, **kwargs):
        raise DatabaseError("down")

    monkeypatch.setattr(FuelStation.objects, "count", broken)
    response = client.get("/api/health/")
    assert response.status_code == 503
    assert response.json()["database"] == "error"


def test_health_reports_cache_failure(client, monkeypatch):
    monkeypatch.setattr("apps.common.views.cache.get", lambda key: None)
    response = client.get("/api/health/")
    assert response.status_code == 503
    assert response.json()["cache"] == "error"


def test_openapi_schema_documents_the_route_endpoint(client):
    response = client.get("/api/schema/", HTTP_ACCEPT="application/json")
    assert response.status_code == 200
    schema = response.json()
    operations = schema["paths"]["/api/v1/route/"]
    assert set(operations) == {"get", "post"}
    assert {p["name"] for p in operations["get"]["parameters"]} >= {"start", "finish", "stop_penalty"}
    assert "RoutePlanResponse" in schema["components"]["schemas"]
    assert "/api/v1/route/map/" not in schema["paths"]


def test_swagger_ui_is_served(client):
    assert client.get("/api/docs/").status_code == 200


def test_admin_changelists_render(admin_client):
    make_station(1, 38.0, -100.0, "3.0")
    call_command("load_places", file="tests/fixtures/places_sample.csv", stdout=StringIO())
    for url in ("/admin/stations/fuelstation/", "/admin/places/place/", "/admin/common/dataimport/"):
        assert admin_client.get(url).status_code == 200, url


class _Teapot(ServiceError):
    status_code = 418
    code = "teapot"


@pytest.mark.parametrize(
    ("exc", "status", "code"),
    [
        (_Teapot("short and stout", details={"k": "v"}), 418, "teapot"),
        (ServiceError("boom"), 500, "internal_error"),
        (exceptions.ValidationError({"start": ["required"]}), 400, "invalid_request"),
        (exceptions.NotFound(), 404, "not_found"),
        (exceptions.Throttled(wait=None), 429, "throttled"),
        (Http404(), 404, "error"),
    ],
)
def test_exception_handler_envelope(exc, status, code):
    response = api_exception_handler(exc, {})
    assert response.status_code == status
    assert response.data["error"]["code"] == code
    assert set(response.data["error"]) == {"code", "message", "details"}


def test_exception_handler_leaves_unexpected_errors_to_django():
    assert api_exception_handler(RuntimeError("bug"), {}) is None


def test_migrations_are_in_sync_with_models():
    call_command("makemigrations", "--check", "--dry-run", stdout=StringIO())


def test_model_string_representations(world):
    from apps.common.models import DataImport
    from apps.places.models import Place

    station = world["stations"]["mile_440"]
    assert str(station) == "STATION 4 (Rolla, MO)"
    assert str(Place.objects.get(name="Westville")) == "Westville, KS"
    record = DataImport(dataset="x", sha256="a" * 64, row_count=3)
    assert str(record) == "x (3 rows, aaaaaaaaaaaa)"


def test_settings_accept_lowercase_log_level(monkeypatch):
    """Regression: compose passes LOG_LEVEL=info and dictConfig only accepts upper case."""
    import importlib
    import logging

    from config.settings import base

    monkeypatch.setenv("LOG_LEVEL", "info")
    reloaded = importlib.reload(base)
    try:
        level = reloaded.LOGGING["root"]["level"]
        assert level == "INFO"
        assert level in logging.getLevelNamesMapping()
    finally:
        monkeypatch.delenv("LOG_LEVEL")
        importlib.reload(base)


def test_openapi_operations_are_tagged(client):
    paths = client.get("/api/schema/", HTTP_ACCEPT="application/json").json()["paths"]
    assert paths["/api/v1/route/"]["get"]["tags"] == ["Route planning"]
    assert paths["/api/health/"]["get"]["tags"] == ["Operations"]


def test_https_flag_enables_transport_security(monkeypatch):
    import importlib

    from config.settings import base

    monkeypatch.setenv("DJANGO_HTTPS", "1")
    try:
        reloaded = importlib.reload(base)
        assert reloaded.SECURE_SSL_REDIRECT is True
        assert reloaded.SESSION_COOKIE_SECURE is reloaded.CSRF_COOKIE_SECURE is True
        assert reloaded.SECURE_HSTS_SECONDS > 0
    finally:
        monkeypatch.delenv("DJANGO_HTTPS")
        importlib.reload(base)
