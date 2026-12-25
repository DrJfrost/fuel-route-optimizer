from decimal import Decimal

import numpy as np
import pytest

from apps.routing.services.planner import NoFeasiblePlan, PlanOptions, StationDataMissing, plan_trip
from apps.routing.services.routes import get_route
from apps.stations.index import get_station_index, invalidate_station_index
from apps.stations.models import FuelStation
from core.geo import LatLon
from tests.conftest import EAST, ROUTE_POINTS, WEST, osrm_payload

pytestmark = pytest.mark.django_db

DEFAULTS = PlanOptions(start_fuel=1.0, stop_penalty=10.0, corridor_miles=5.0)


def test_plans_one_stop_at_the_cheapest_reachable_station(world, osrm_ok):
    plan = plan_trip("Westville, KS", "Eastburg, IL", DEFAULTS)

    assert plan.route.distance_miles == pytest.approx(686, abs=2)  # 653 straight-line miles x 1.05
    assert plan.candidate_stations == 5  # the Minnesota station is far from the route
    (stop,) = plan.stops
    assert stop.station == world["stations"]["mile_440"]  # $2.79, cheapest within range
    assert stop.mile_marker == pytest.approx(457, abs=2)
    # Arrives with ~43 miles left, buys exactly what is needed to finish with an empty tank.
    assert stop.gallons == Decimal(str(round(plan.route.distance_miles - 500, 0) / 10)).quantize(Decimal("0.001"))
    assert stop.cost == (stop.gallons * Decimal("2.79")).quantize(Decimal("0.01"))
    assert plan.total_cost == stop.cost
    assert plan.gallons_purchased == stop.gallons
    assert plan.start_fuel_gallons == Decimal("50.000")
    assert plan.end_fuel_gallons == Decimal("0.000")
    assert plan.average_price_paid == Decimal("2.790")
    assert plan.external_calls == {"routing": 1, "geocoding": 0, "total": 1}


def test_second_identical_plan_makes_no_external_calls(world, osrm_ok, upstream):
    plan_trip("Westville, KS", "Eastburg, IL", DEFAULTS)
    again = plan_trip("Westville, KS", "Eastburg, IL", DEFAULTS)
    assert again.route.cached is True
    assert again.external_calls["total"] == 0
    assert upstream.count() == 1


def test_stop_penalty_controls_micro_stops(world, osrm_ok):
    # With a 0.5-mile corridor the $2.79 (0.7 mi off-route) station is out of reach.
    narrow = PlanOptions(start_fuel=1.0, stop_penalty=10.0, corridor_miles=0.5)
    practical = plan_trip("Westville, KS", "Eastburg, IL", narrow)
    assert [s.station.city for s in practical.stops] == ["Butler"]

    cheapest = plan_trip("Westville, KS", "Eastburg, IL", PlanOptions(1.0, 0.0, 0.5))
    assert [s.station.city for s in cheapest.stops] == ["Butler", "Saint Louis"]
    assert cheapest.total_cost < practical.total_cost


def test_short_trip_needs_no_stop(world, upstream):
    upstream.on("osrm.test", osrm_payload(ROUTE_POINTS[:10]))
    plan = plan_trip("Westville, KS", "38.0,-97.75", DEFAULTS)
    assert plan.stops == ()
    assert plan.total_cost == Decimal("0.00")
    assert plan.average_price_paid is None


def test_low_start_fuel_that_cannot_reach_a_station_is_infeasible(world, osrm_ok):
    with pytest.raises(NoFeasiblePlan) as excinfo:
        plan_trip("Westville, KS", "Eastburg, IL", PlanOptions(start_fuel=0.1))
    assert excinfo.value.details["gap_start_mile"] == 0
    assert excinfo.value.details["gap_end_mile"] == pytest.approx(114, abs=2)
    assert "start_fuel" in excinfo.value.details["hint"]


def test_missing_station_data_is_reported(world, osrm_ok):
    FuelStation.objects.all().delete()
    invalidate_station_index()
    with pytest.raises(StationDataMissing):
        plan_trip("Westville, KS", "Eastburg, IL", DEFAULTS)


def test_plan_options_from_settings(settings):
    settings.DEFAULT_STOP_PENALTY_USD = 7.5
    settings.DEFAULT_CORRIDOR_MILES = 3.0
    assert PlanOptions.from_settings() == PlanOptions(1.0, 7.5, 3.0)
    assert PlanOptions.from_settings(stop_penalty=0.0, corridor_miles=None).stop_penalty == 0.0


# --- Route service -------------------------------------------------------------------------------
def test_route_is_simplified_and_cached(upstream, settings):
    dense = [(38.0, -100.0 + i * 0.001) for i in range(2001)]  # 2,001 collinear points
    upstream.on("osrm.test", osrm_payload(dense, duration_s=7200))
    first = get_route(LatLon(*WEST), LatLon(*EAST))
    second = get_route(LatLon(*WEST), LatLon(*EAST))
    assert len(first.points) == 2  # a straight line simplifies to its endpoints
    assert (first.cached, second.cached) == (False, True)
    np.testing.assert_allclose(first.points, second.points)
    assert first.encoded == second.encoded
    assert second.duration_seconds == 7200
    assert upstream.count() == 1


def test_route_with_empty_geometry_falls_back_to_straight_line(upstream):
    payload = osrm_payload(ROUTE_POINTS)
    payload["routes"][0]["geometry"] = ""
    upstream.on("osrm.test", payload)
    route = get_route(LatLon(*WEST), LatLon(*EAST))
    np.testing.assert_allclose(route.points, [WEST, EAST])


# --- Station index -------------------------------------------------------------------------------
def test_station_index_is_reused_until_data_changes(world):
    first = get_station_index()
    assert len(first) == 6
    assert get_station_index() is first
    invalidate_station_index()
    assert get_station_index() is not first


def test_empty_station_index(db):
    index = get_station_index()
    assert len(index) == 0
    assert index.version == "empty"
    assert index.xyz.shape == (0, 3)
