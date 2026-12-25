from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.csp import CSP
from django.views import View
from django.views.decorators.csp import csp_override
from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.views import APIView

from apps.common.exceptions import ServiceError
from apps.routing.presenters import present
from apps.routing.serializers import ErrorSerializer, RoutePlanRequestSerializer, RoutePlanResponseSerializer
from apps.routing.services.planner import PlanOptions, plan_trip

_ERRORS = {
    400: OpenApiResponse(ErrorSerializer, description="Invalid parameters"),
    422: OpenApiResponse(
        ErrorSerializer, description="Location not found / outside the USA, no route, or no feasible fuel plan"
    ),
    429: OpenApiResponse(ErrorSerializer, description="Rate limited"),
    503: OpenApiResponse(ErrorSerializer, description="Routing/geocoding service or station data unavailable"),
}
_EXAMPLE = OpenApiExample(
    "New York to Los Angeles",
    value={"start": "New York, NY", "finish": "Los Angeles, CA"},
    request_only=True,
)


def _plan_payload(request: HttpRequest, data: Any) -> dict[str, Any]:
    serializer = RoutePlanRequestSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    params = serializer.validated_data
    options = PlanOptions(
        start_fuel=params["start_fuel"],
        stop_penalty=params["stop_penalty"],
        corridor_miles=params["corridor_miles"],
        reserve_miles=params["reserve_miles"],
    )
    plan = plan_trip(params["start"], params["finish"], options)
    query = urlencode({"start": params["start"], "finish": params["finish"], **_non_default(options)})
    map_url = request.build_absolute_uri(f"{reverse('route-map')}?{query}")
    return present(plan, map_url=map_url)


def _non_default(options: PlanOptions) -> dict[str, float]:
    defaults = PlanOptions.from_settings()
    return {
        name: getattr(options, name)
        for name in ("start_fuel", "stop_penalty", "corridor_miles", "reserve_miles")
        if getattr(options, name) != getattr(defaults, name)
    }


class RoutePlanView(APIView):
    """Plan the cheapest fuel stops between two US locations."""

    @extend_schema(
        operation_id="route_plan_get",
        tags=["Route planning"],
        summary="Plan a route with optimal fuel stops (query string)",
        parameters=[RoutePlanRequestSerializer],
        responses={200: RoutePlanResponseSerializer, **_ERRORS},
    )
    def get(self, request: Request) -> Response:
        return Response(_plan_payload(request, request.query_params))

    @extend_schema(
        operation_id="route_plan_post",
        tags=["Route planning"],
        summary="Plan a route with optimal fuel stops (JSON body)",
        request=RoutePlanRequestSerializer,
        responses={200: RoutePlanResponseSerializer, **_ERRORS},
        examples=[_EXAMPLE],
    )
    def post(self, request: Request) -> Response:
        return Response(_plan_payload(request, request.data))


_MAP_CSP = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF, CSP.NONCE, "https://unpkg.com"],
    # Leaflet positions tiles and markers with inline styles.
    "style-src": [CSP.SELF, CSP.UNSAFE_INLINE, "https://unpkg.com"],
    "img-src": [CSP.SELF, "data:", "https://tile.openstreetmap.org", "https://*.tile.openstreetmap.org"],
    "connect-src": [CSP.SELF],
    "base-uri": [CSP.NONE],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
    "object-src": [CSP.NONE],
}


@extend_schema(exclude=True)
class RouteMapView(View):
    """Interactive Leaflet map of a plan. Same parameters as the JSON endpoint.

    Uses the same planner, so for a route that was just requested through the API the routing
    response is served from cache: opening the map costs zero extra routing API calls.
    """

    template_name = "routing/map.html"
    # Same per-IP limit as the JSON API: this page runs the full planner too.
    throttle_classes = api_settings.DEFAULT_THROTTLE_CLASSES

    @csp_override(_MAP_CSP)
    def get(self, request: HttpRequest) -> HttpResponse:
        response = self._render(request)
        # The site default is "same-origin" (no Referer to other sites), but OpenStreetMap blocks
        # tile requests without one, so this page shares its origin (not path or query).
        response["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    def _render(self, request: HttpRequest) -> HttpResponse:
        form = {key: request.GET.get(key, "") for key in ("start", "finish")}
        # Keep advanced options when the form is resubmitted.
        context_options = {
            key: request.GET[key]
            for key in ("start_fuel", "stop_penalty", "corridor_miles", "reserve_miles")
            if key in request.GET
        }
        context: dict[str, Any] = {"form": form, "options": context_options, "plan": None, "error": None}
        if not (form["start"] or form["finish"]):
            return render(request, self.template_name, context)
        if not all(throttle().allow_request(request, self) for throttle in self.throttle_classes):
            context["error"] = {"message": "Too many requests; please wait a minute and try again.", "details": {}}
            return render(request, self.template_name, context, status=429)

        serializer = RoutePlanRequestSerializer(data=request.GET)
        if not serializer.is_valid():
            context["error"] = {"message": "Please provide a valid start and finish.", "details": serializer.errors}
            return render(request, self.template_name, context, status=400)
        try:
            context["plan"] = _plan_payload(request, request.GET)
        except ServiceError as exc:
            context["error"] = {"message": exc.message, "details": exc.details}
            return render(request, self.template_name, context, status=exc.status_code)
        return render(request, self.template_name, context)
