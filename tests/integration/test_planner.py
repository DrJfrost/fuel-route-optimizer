from decimal import Decimal

import numpy as np
import pytest

from apps.routing.services.planner import NoFeasiblePlan, PlanOptions, StationDataMissing, plan_trip
from apps.routing.services.routes import get_route
from apps.stations.index import get_station_index, invalidate_station_index
from apps.stations.models import FuelStation
from core.geo import LatLon
from tests.conftest import EAST, ROUTE_POINTS, WEST, make_place, make_station, osrm_payload

pytestmark = pytest.mark.django_db

DEFAULTS = PlanOptions(start_fuel=1.0, stop_penalty=10.0, corridor_miles=5.0)


def test_plans_one_stop_at_the_cheapest_reachable_station(world, osrm_ok):
    plan = plan_trip("Westville, KS", "Eastburg, IL", DEFAULTS)

    assert plan.route.distance_miles == pytest.approx(686, abs=2)  # 653 straight-line miles x 1.05
    assert plan.candidate_stations == 5  # the Minnesota station is far from the route
    (stop,) = plan.stops
    assert stop.station == world["stations"]["mile_440"]  # $2.79, cheapest within range
    assert stop.mile_marker == pytest.approx(457, abs=2)
    # Buys what is needed to finish, including the 2 x 0.7 mi detour to the station's town;
    # the grid rounds distances up, so the margin is positive but under 0.25 gal.
    assert stop.offset_miles == 0.7
    needed = (plan.route.distance_miles - 500 + 2 * 0.69) / 10
    assert needed <= float(stop.gallons) <= needed + 0.25
    assert stop.cost == (stop.gallons * Decimal("2.79")).quantize(Decimal("0.01"))
    assert plan.total_cost == stop.cost
    assert plan.gallons_purchased == stop.gallons
    assert plan.start_fuel_gallons == Decimal("50.000")
    assert Decimal("0.000") <= plan.end_fuel_gallons < Decimal("0.25")
    assert float(plan.gallons_burned) == pytest.approx((plan.route.distance_miles + 1.4) / 10, abs=0.01)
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
    make_place("Midway", "KS", 38.0, -97.75)  # coordinates must be near a US town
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
    assert set(first.opis_ids) == {1, 2, 3, 4, 5, 6}
    assert get_station_index() is first
    invalidate_station_index()
    assert get_station_index() is not first


def test_empty_station_index(db):
    index = get_station_index()
    assert len(index) == 0
    assert index.version == "empty"
    assert index.xyz.shape == (0, 3)


def test_canadian_stations_are_excluded_unless_allowed(world, settings):
    make_station(99, 38.0, -95.0, "1.00000000", city="Windsor", region="ON", country="CA")
    assert 99 not in get_station_index().opis_ids
    settings.ALLOW_CANADIAN_STATIONS = True
    invalidate_station_index()
    assert 99 in get_station_index().opis_ids


def test_reimport_during_a_request_is_retried_not_a_500(world, osrm_ok, monkeypatch):
    """Station primary keys change on reload; lookups use the stable OPIS id and retry once."""
    import apps.routing.services.planner as planner_module

    real_optimise = planner_module._optimise
    calls = []

    def flaky(*args, **kwargs):
        corridor, plan, stations = real_optimise(*args, **kwargs)
        calls.append(1)
        return corridor, plan, (None if len(calls) == 1 else stations)  # first attempt sees stale data

    monkeypatch.setattr(planner_module, "_optimise", flaky)
    plan = plan_trip("Westville, KS", "Eastburg, IL", DEFAULTS)
    assert len(calls) == 2
    assert plan.stops[0].station.city == "Rolla"


def test_persistently_stale_data_reports_503(world, osrm_ok, monkeypatch):
    import apps.routing.services.planner as planner_module

    real_optimise = planner_module._optimise
    monkeypatch.setattr(planner_module, "_optimise", lambda *a, **k: (*real_optimise(*a, **k)[:2], None))
    with pytest.raises(StationDataMissing, match="changed while planning"):
        plan_trip("Westville, KS", "Eastburg, IL", DEFAULTS)


def test_station_lookup_survives_a_reload_with_new_primary_keys(world, osrm_ok):
    before = plan_trip("Westville, KS", "Eastburg, IL", DEFAULTS).stops[0].station
    for station in FuelStation.objects.all():  # simulate `load_fuel_stations --force`
        station.delete()
        station.pk = None
        station.save()
    after = plan_trip("Westville, KS", "Eastburg, IL", DEFAULTS).stops[0].station
    assert after.opis_id == before.opis_id
    assert after.pk != before.pk


def test_short_trip_with_no_station_nearby_has_no_burned_value(world, upstream):
    make_place("Far West", "KS", 38.0, -101.9)
    make_place("Farther West", "KS", 38.0, -101.6)
    upstream.on("osrm.test", osrm_payload([(38.0, -101.9), (38.0, -101.6)]))
    plan = plan_trip("Far West, KS", "Farther West, KS", DEFAULTS)
    assert plan.candidate_stations == 0
    assert plan.fuel_burned_value is None


@pytest.mark.parametrize(
    ("options", "hint"),
    [
        (PlanOptions(start_fuel=0.1), "Start with more fuel"),
        (PlanOptions(start_fuel=1.0, corridor_miles=0.1), "a wider corridor_miles may help"),
        (PlanOptions(start_fuel=1.0, corridor_miles=25.0), "no station along this stretch of the route"),
    ],
)
def test_infeasible_hints_match_the_cause(world, upstream, options, hint):
    FuelStation.objects.exclude(city__in=["Ellis"]).delete()  # leaves a > 500-mile gap
    invalidate_station_index()
    upstream.on("osrm.test", osrm_payload(ROUTE_POINTS, road_factor=1.05))
    with pytest.raises(NoFeasiblePlan) as excinfo:
        plan_trip("Westville, KS", "Eastburg, IL", options)
    assert hint in excinfo.value.details["hint"]
