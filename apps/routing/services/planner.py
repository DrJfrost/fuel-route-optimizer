"""Orchestrates a trip plan: geocode -> route (cached) -> stations in corridor -> optimise."""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from rest_framework import status

from apps.common.exceptions import ServiceError
from apps.common.http import ExternalCallLog
from apps.places.services.geocoding import Geocoder, ResolvedLocation
from apps.routing.services.routes import RouteGeometry, get_route
from apps.stations.index import StationIndex, get_station_index, invalidate_station_index
from apps.stations.models import FuelStation
from core.corridor import match_stations
from core.optimizer import InfeasiblePlanError, plan_fuel_stops

CENT = Decimal("0.01")
TENTH = Decimal("0.1")


class NoFeasiblePlan(ServiceError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    code = "no_feasible_fuel_plan"


class StationDataMissing(ServiceError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "station_data_not_loaded"


@dataclass(frozen=True, slots=True)
class PlanOptions:
    start_fuel: float = 1.0  # fraction of a full tank at departure
    stop_penalty: float = 10.0  # USD a stop must save to be worth making
    corridor_miles: float = 5.0  # max distance from the route to consider a station

    @classmethod
    def from_settings(cls, **overrides: float | None) -> PlanOptions:
        values = {
            "start_fuel": 1.0,
            "stop_penalty": settings.DEFAULT_STOP_PENALTY_USD,
            "corridor_miles": settings.DEFAULT_CORRIDOR_MILES,
        }
        values.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**values)


@dataclass(frozen=True, slots=True)
class PlannedStop:
    sequence: int
    station: FuelStation
    mile_marker: float
    offset_miles: float
    price_per_gallon: Decimal
    gallons: Decimal
    cost: Decimal
    fuel_on_arrival_gallons: Decimal
    fuel_on_departure_gallons: Decimal


@dataclass(frozen=True, slots=True)
class TripPlan:
    start: ResolvedLocation
    finish: ResolvedLocation
    route: RouteGeometry
    stops: tuple[PlannedStop, ...]
    options: PlanOptions
    range_miles: float
    mpg: float
    total_cost: Decimal
    gallons_purchased: Decimal
    gallons_burned: Decimal
    start_fuel_gallons: Decimal
    end_fuel_gallons: Decimal
    candidate_stations: int
    external_calls: dict[str, int]
    elapsed_ms: float

    @property
    def average_price_paid(self) -> Decimal | None:
        if not self.gallons_purchased:
            return None
        return (self.total_cost / self.gallons_purchased).quantize(Decimal("0.001"), ROUND_HALF_UP)


def _gallons(value: float) -> Decimal:
    return Decimal(repr(float(value))).quantize(Decimal("0.001"), ROUND_HALF_UP)


def plan_trip(start_query: str, finish_query: str, options: PlanOptions) -> TripPlan:
    started = time.perf_counter()
    range_miles, mpg = settings.VEHICLE_RANGE_MILES, settings.VEHICLE_MPG

    with ExternalCallLog() as calls:
        geocoder = Geocoder.from_settings()
        start = geocoder.resolve(start_query)
        finish = geocoder.resolve(finish_query)
        route = get_route(start.point, finish.point)

    for _attempt in range(2):
        index = get_station_index()
        if len(index) == 0:
            msg = "Fuel station data has not been loaded (run `manage.py load_fuel_stations`)."
            raise StationDataMissing(msg)
        corridor, plan, stations = _optimise(route, index, options, range_miles, mpg)
        if stations is not None:
            break
        invalidate_station_index()  # data was re-imported mid-request: rebuild and retry once
    else:
        msg = "Fuel station data changed while planning; please retry."
        raise StationDataMissing(msg)

    stops: list[PlannedStop] = []
    for sequence, purchase in enumerate(plan.purchases, start=1):
        station = stations[int(index.opis_ids[corridor.station_rows[purchase.candidate]])]
        gallons = _gallons(purchase.gallons)
        stops.append(
            PlannedStop(
                sequence=sequence,
                station=station,
                mile_marker=round(purchase.mile_marker, 1),
                offset_miles=round(purchase.detour_miles, 1),
                price_per_gallon=station.retail_price,
                gallons=gallons,
                cost=(gallons * station.retail_price).quantize(CENT, ROUND_HALF_UP),
                fuel_on_arrival_gallons=_gallons(purchase.fuel_on_arrival_miles / mpg),
                fuel_on_departure_gallons=_gallons(purchase.fuel_on_departure_miles / mpg),
            )
        )

    return TripPlan(
        start=start,
        finish=finish,
        route=route,
        stops=tuple(stops),
        options=options,
        range_miles=range_miles,
        mpg=mpg,
        total_cost=sum((stop.cost for stop in stops), Decimal("0.00")),
        gallons_purchased=sum((stop.gallons for stop in stops), Decimal("0.000")),
        gallons_burned=_gallons(plan.gallons_burned),
        start_fuel_gallons=_gallons(plan.start_fuel_miles / mpg),
        end_fuel_gallons=_gallons(max(plan.end_fuel_miles, 0.0) / mpg),
        candidate_stations=len(corridor),
        external_calls={
            "routing": calls.count("routing"),
            "geocoding": calls.count("geocoding"),
            "total": calls.count(),
        },
        elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
    )


def _optimise(route: RouteGeometry, index: StationIndex, options: PlanOptions, range_miles: float, mpg: float):
    """Match stations, optimise, and load the chosen stations (``None`` if the index is stale)."""
    corridor = match_stations(
        route.points,
        route.distance_miles,
        index.latitude,
        index.longitude,
        options.corridor_miles,
        station_xyz=index.xyz,
    )
    try:
        plan = plan_fuel_stops(
            corridor.mile_markers,
            index.price[corridor.station_rows],
            route.distance_miles,
            tank_range_miles=range_miles,
            mpg=mpg,
            start_fuel_miles=options.start_fuel * range_miles,
            stop_penalty=options.stop_penalty,
            detour_miles=corridor.offsets_miles,
        )
    except InfeasiblePlanError as exc:
        details = {
            "gap_start_mile": round(exc.gap_start_mile, 1),
            "gap_end_mile": round(exc.gap_end_mile, 1),
            "range_miles": range_miles,
            "corridor_miles": options.corridor_miles,
            "hint": "Try a wider corridor_miles or a higher start_fuel.",
        }
        raise NoFeasiblePlan(str(exc), details=details) from exc

    wanted = {int(index.opis_ids[corridor.station_rows[p.candidate]]) for p in plan.purchases}
    stations = FuelStation.objects.in_bulk(wanted, field_name="opis_id")
    return corridor, plan, (stations if len(stations) == len(wanted) else None)
