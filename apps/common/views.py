from __future__ import annotations

import logging

from django.core.cache import cache
from django.db import DatabaseError
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.places.models import Place
from apps.stations.models import FuelStation

logger = logging.getLogger(__name__)


class HealthView(APIView):
    """Liveness/readiness probe used by docker compose and load balancers."""

    throttle_classes = []

    @extend_schema(
        summary="Health check",
        tags=["Operations"],
        responses=inline_serializer(
            "Health",
            {
                "status": serializers.CharField(),
                "database": serializers.CharField(),
                "cache": serializers.CharField(),
                "stations": serializers.IntegerField(),
                "places": serializers.IntegerField(),
            },
        ),
    )
    def get(self, request: Request) -> Response:
        body: dict[str, object] = {"status": "ok", "database": "ok", "cache": "ok", "stations": 0, "places": 0}
        try:
            body["stations"] = FuelStation.objects.count()
            body["places"] = Place.objects.count()
        except DatabaseError:
            logger.exception("Health check: database unavailable")
            body["status"] = body["database"] = "error"
        try:
            cache.set("health:ping", "pong", timeout=10)
            if cache.get("health:ping") != "pong":
                raise RuntimeError("cache round-trip failed")  # noqa: TRY301
        except Exception:
            logger.exception("Health check: cache unavailable")
            body["status"] = body["cache"] = "error"
        if body["status"] == "ok" and not body["stations"]:
            body["status"] = "degraded"  # up, but reference data has not been loaded yet
        return Response(body, status=200 if body["status"] != "error" else 503)
