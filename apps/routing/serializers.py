"""Request validation and (documentation-grade) response shapes for the route API."""

from __future__ import annotations

from django.conf import settings
from rest_framework import serializers


class RoutePlanRequestSerializer(serializers.Serializer):
    start = serializers.CharField(
        max_length=200, help_text="Start location in the USA: 'City, ST', 'lat,lon' or an address."
    )
    finish = serializers.CharField(max_length=200, help_text="Finish location in the USA (same formats).")
    start_fuel = serializers.FloatField(
        required=False,
        min_value=0.05,
        max_value=1.0,
        default=1.0,
        help_text=(
            "Fuel in the tank at departure as a fraction of a full tank (default 1 = full; minimum "
            "0.05 = 25 miles, enough to reach a station near the start)."
        ),
    )
    reserve_miles = serializers.FloatField(
        required=False,
        min_value=0.0,
        max_value=100.0,
        default=0.0,
        help_text="Safety reserve: the plan never lets the tank drop below this many miles of range.",
    )
    stop_penalty = serializers.FloatField(
        required=False,
        min_value=0.0,
        max_value=1000.0,
        default=None,
        allow_null=True,
        help_text=(
            "Dollars a fuel stop must save to be worth making (default 10). "
            "0 returns the absolute cheapest fuel bill, even if that means tiny top-ups."
        ),
    )
    corridor_miles = serializers.FloatField(
        required=False,
        min_value=0.5,
        max_value=25.0,
        default=None,
        allow_null=True,
        help_text="How far from the route a station may be (default 5 miles).",
    )

    def validate(self, attrs: dict) -> dict:
        if attrs.get("reserve_miles", 0.0) >= attrs.get("start_fuel", 1.0) * settings.VEHICLE_RANGE_MILES:
            raise serializers.ValidationError({"reserve_miles": "Must be less than the fuel in the tank at departure."})
        attrs["stop_penalty"] = (
            settings.DEFAULT_STOP_PENALTY_USD if attrs.get("stop_penalty") is None else attrs["stop_penalty"]
        )
        attrs["corridor_miles"] = (
            settings.DEFAULT_CORRIDOR_MILES if attrs.get("corridor_miles") is None else attrs["corridor_miles"]
        )
        return attrs


# ---- Response (used for OpenAPI docs and contract tests) ----------------------------------------
class LocationSerializer(serializers.Serializer):
    query = serializers.CharField()
    label = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    source = serializers.ChoiceField(choices=["gazetteer", "coordinates", "geocoder"])


class RouteSerializer(serializers.Serializer):
    distance_miles = serializers.FloatField()
    duration_hours = serializers.FloatField()
    polyline = serializers.CharField(help_text="Google encoded polyline (precision 5) of the route.")
    points = serializers.IntegerField(help_text="Number of points in the (simplified) route geometry.")


class StationSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    opis_id = serializers.IntegerField()
    name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()


class FuelStopSerializer(serializers.Serializer):
    sequence = serializers.IntegerField()
    station = StationSerializer()
    mile_marker = serializers.FloatField(help_text="Miles from the start of the route.")
    offset_miles = serializers.FloatField(help_text="Distance from the route to the station's town.")
    price_per_gallon = serializers.DecimalField(max_digits=10, decimal_places=8)
    gallons = serializers.DecimalField(max_digits=8, decimal_places=3)
    cost = serializers.DecimalField(max_digits=10, decimal_places=2)
    fuel_on_arrival_gallons = serializers.DecimalField(max_digits=8, decimal_places=3)
    fuel_on_departure_gallons = serializers.DecimalField(max_digits=8, decimal_places=3)


class SummarySerializer(serializers.Serializer):
    total_fuel_cost = serializers.DecimalField(max_digits=10, decimal_places=2, help_text="USD spent at fuel stops.")
    currency = serializers.CharField()
    stops = serializers.IntegerField()
    gallons_purchased = serializers.DecimalField(max_digits=10, decimal_places=3)
    gallons_burned = serializers.DecimalField(
        max_digits=10, decimal_places=3, help_text="(Route distance + detours to stations) / mpg."
    )
    start_fuel_gallons = serializers.DecimalField(max_digits=8, decimal_places=3)
    end_fuel_gallons = serializers.DecimalField(max_digits=8, decimal_places=3)
    average_price_per_gallon = serializers.DecimalField(max_digits=8, decimal_places=3, allow_null=True)
    fuel_burned_value = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        allow_null=True,
        help_text="Value of all fuel burned on the trip, starting tank included (at the average price paid).",
    )
    note = serializers.CharField(help_text="Plain-language explanation of what the totals mean.")


class VehicleSerializer(serializers.Serializer):
    range_miles = serializers.FloatField()
    mpg = serializers.FloatField()
    tank_gallons = serializers.FloatField()


class OptionsSerializer(serializers.Serializer):
    start_fuel = serializers.FloatField()
    stop_penalty = serializers.FloatField()
    corridor_miles = serializers.FloatField()
    reserve_miles = serializers.FloatField()


class ExternalCallsSerializer(serializers.Serializer):
    routing = serializers.IntegerField()
    geocoding = serializers.IntegerField()
    total = serializers.IntegerField()


class MetaSerializer(serializers.Serializer):
    elapsed_ms = serializers.FloatField()
    route_cached = serializers.BooleanField()
    routing_provider = serializers.CharField()
    candidate_stations = serializers.IntegerField()
    external_api_calls = ExternalCallsSerializer()


class MapSerializer(serializers.Serializer):
    url = serializers.URLField(help_text="Interactive Leaflet map of this plan (reuses the cached route).")
    geojson = serializers.JSONField(help_text="GeoJSON FeatureCollection: route line, start/finish, fuel stops.")


class RoutePlanResponseSerializer(serializers.Serializer):
    start = LocationSerializer()
    finish = LocationSerializer()
    vehicle = VehicleSerializer()
    options = OptionsSerializer()
    route = RouteSerializer()
    fuel_stops = FuelStopSerializer(many=True)
    summary = SummarySerializer()
    map = MapSerializer()
    meta = MetaSerializer()


class ErrorBodySerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    details = serializers.JSONField()


class ErrorSerializer(serializers.Serializer):
    error = ErrorBodySerializer()
