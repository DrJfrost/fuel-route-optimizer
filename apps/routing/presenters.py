"""Turn a :class:`TripPlan` into the JSON payload (including a GeoJSON map)."""

from __future__ import annotations

from typing import Any

from apps.routing.services.planner import PlannedStop, TripPlan

ROUTE_COLOR = "#2563eb"
STOP_COLOR = "#ea580c"


def _station(stop: PlannedStop) -> dict[str, Any]:
    station = stop.station
    return {
        "id": station.pk,
        "opis_id": station.opis_id,
        "name": station.name,
        "address": station.address,
        "city": station.city,
        "state": station.region,
        "latitude": station.latitude,
        "longitude": station.longitude,
    }


def _point(lat: float, lon: float, properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": properties}


def build_geojson(plan: TripPlan) -> dict[str, Any]:
    """FeatureCollection with simplestyle hints, so it renders as-is on geojson.io."""
    coordinates = [[round(float(lon), 5), round(float(lat), 5)] for lat, lon in plan.route.points]
    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coordinates},
            "properties": {
                "kind": "route",
                "distance_miles": round(plan.route.distance_miles, 1),
                "stroke": ROUTE_COLOR,
                "stroke-width": 4,
            },
        },
        _point(
            plan.start.latitude,
            plan.start.longitude,
            {"kind": "start", "label": plan.start.label, "marker-color": "#16a34a", "marker-symbol": "s"},
        ),
        _point(
            plan.finish.latitude,
            plan.finish.longitude,
            {"kind": "finish", "label": plan.finish.label, "marker-color": "#dc2626", "marker-symbol": "f"},
        ),
    ]
    features.extend(
        _point(
            stop.station.latitude,
            stop.station.longitude,
            {
                "kind": "fuel_stop",
                "sequence": stop.sequence,
                "name": stop.station.name,
                "address": stop.station.address,
                "city": f"{stop.station.city}, {stop.station.region}",
                "mile_marker": stop.mile_marker,
                "price_per_gallon": float(stop.price_per_gallon),
                "gallons": float(stop.gallons),
                "cost": float(stop.cost),
                "marker-color": STOP_COLOR,
                "marker-symbol": str(stop.sequence) if stop.sequence < 10 else "fuel",
            },
        )
        for stop in plan.stops
    )
    return {"type": "FeatureCollection", "features": features}


def present(plan: TripPlan, *, map_url: str) -> dict[str, Any]:
    route = plan.route
    return {
        "start": _location(plan.start),
        "finish": _location(plan.finish),
        "vehicle": {"range_miles": plan.range_miles, "mpg": plan.mpg, "tank_gallons": plan.range_miles / plan.mpg},
        "options": {
            "start_fuel": plan.options.start_fuel,
            "stop_penalty": plan.options.stop_penalty,
            "corridor_miles": plan.options.corridor_miles,
            "reserve_miles": plan.options.reserve_miles,
        },
        "route": {
            "distance_miles": round(route.distance_miles, 1),
            "duration_hours": round(route.duration_seconds / 3600, 2),
            "polyline": route.encoded,
            "points": len(route.points),
        },
        "fuel_stops": [
            {
                "sequence": stop.sequence,
                "station": _station(stop),
                "mile_marker": stop.mile_marker,
                "offset_miles": stop.offset_miles,
                "price_per_gallon": stop.price_per_gallon,
                "gallons": stop.gallons,
                "cost": stop.cost,
                "fuel_on_arrival_gallons": stop.fuel_on_arrival_gallons,
                "fuel_on_departure_gallons": stop.fuel_on_departure_gallons,
            }
            for stop in plan.stops
        ],
        "summary": {
            "total_fuel_cost": plan.total_cost,
            "currency": "USD",
            "stops": len(plan.stops),
            "gallons_purchased": plan.gallons_purchased,
            "gallons_burned": plan.gallons_burned,
            "start_fuel_gallons": plan.start_fuel_gallons,
            "end_fuel_gallons": plan.end_fuel_gallons,
            "average_price_per_gallon": plan.average_price_paid,
            "fuel_burned_value": plan.fuel_burned_value,
            "note": _summary_note(plan),
        },
        "map": {"url": map_url, "geojson": build_geojson(plan)},
        "meta": {
            "elapsed_ms": plan.elapsed_ms,
            "route_cached": route.cached,
            "routing_provider": route.source,
            "candidate_stations": plan.candidate_stations,
            "external_api_calls": plan.external_calls,
        },
    }


def _location(location: Any) -> dict[str, Any]:
    return {
        "query": location.query,
        "label": location.label,
        "latitude": location.latitude,
        "longitude": location.longitude,
        "source": location.source,
    }


def _summary_note(plan: TripPlan) -> str:
    start = f"{plan.start_fuel_gallons.normalize():f} gal"
    if not plan.stops:
        return (
            f"No fuel stop needed: the trip burns {plan.gallons_burned:.1f} gal and the vehicle starts with "
            f"{start}, so nothing is bought (total_fuel_cost 0). fuel_burned_value prices the fuel used."
        )
    return (
        f"total_fuel_cost is the money spent at the {len(plan.stops)} fuel stop(s) on this trip. "
        f"The vehicle also starts with {start}; fuel_burned_value prices all "
        f"{plan.gallons_burned:.1f} gal burned, starting tank included."
    )
