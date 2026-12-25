"""The optimizer is the heart of the service, so it is checked three ways:

* hand-written scenarios with known answers,
* property tests against an independent LP solver (``scipy.optimize.linprog``) for the pure
  cheapest plan, and against brute force over stop subsets when a stop penalty applies,
* physical invariants (never empty, never overfilled) on larger random instances.
"""

from itertools import combinations

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from scipy.optimize import linprog

from core.optimizer import FuelPlan, InfeasiblePlanError, plan_fuel_stops


# --- Reference solvers ----------------------------------------------------------------------------
def lp_min_cost(positions, prices, total, tank, start_fuel, mpg, allowed=None):
    """Exact continuous optimum of the purchase LP (None if infeasible)."""
    order = np.argsort(positions, kind="stable")
    pos, price = np.asarray(positions, float)[order], np.asarray(prices, float)[order]
    n = len(pos)
    if start_fuel >= total:
        return 0.0
    if n == 0:
        return None
    a_ub, b_ub = [], []
    for j in range(n):
        arrive = np.zeros(n)
        arrive[:j] = -1  # fuel on arrival at j must be >= 0
        a_ub.append(arrive)
        b_ub.append(start_fuel - pos[j])
        depart = np.zeros(n)
        depart[: j + 1] = 1  # fuel after buying at j must be <= tank
        a_ub.append(depart)
        b_ub.append(tank - start_fuel + pos[j])
    a_ub.append(-np.ones(n))  # reach the destination
    b_ub.append(start_fuel - total)
    allowed_sorted = None if allowed is None else {int(np.flatnonzero(order == i)[0]) for i in allowed}
    bounds = [(0, None) if allowed_sorted is None or i in allowed_sorted else (0, 0) for i in range(n)]
    result = linprog(price / mpg, A_ub=np.array(a_ub), b_ub=np.array(b_ub), bounds=bounds, method="highs")
    return float(result.fun) if result.success else None


def brute_force_objective(positions, prices, total, tank, start_fuel, mpg, penalty):
    best = None
    for size in range(len(positions) + 1):
        for subset in combinations(range(len(positions)), size):
            cost = lp_min_cost(positions, prices, total, tank, start_fuel, mpg, allowed=subset)
            if cost is not None:
                value = cost + penalty * size
                best = value if best is None else min(best, value)
    return best


TOLERANCE = 1e-6  # reported levels come from a real-valued replay


def simulate(plan: FuelPlan, tank: float):
    """Replay the plan with real-valued miles; return the lowest and highest fuel levels seen."""
    fuel, mile, low, high = plan.start_fuel_miles, 0.0, plan.start_fuel_miles, plan.start_fuel_miles
    for purchase in plan.purchases:
        fuel -= max(purchase.mile_marker, 0.0) - mile + purchase.detour_miles
        low = min(low, fuel)
        assert fuel == pytest.approx(purchase.fuel_on_arrival_miles, abs=TOLERANCE)
        fuel += purchase.gallons * plan.mpg
        high = max(high, fuel)
        assert fuel == pytest.approx(purchase.fuel_on_departure_miles, abs=TOLERANCE)
        fuel -= purchase.detour_miles
        mile = max(purchase.mile_marker, 0.0)
    fuel -= plan.total_miles - mile
    low = min(low, fuel)
    assert fuel == pytest.approx(plan.end_fuel_miles, abs=TOLERANCE)
    assert high <= tank + TOLERANCE
    return low, high


# --- Hand-written scenarios -----------------------------------------------------------------------
def test_no_stop_when_start_fuel_covers_trip():
    plan = plan_fuel_stops([100, 200], [3.0, 2.0], 450, tank_range_miles=500, start_fuel_miles=500)
    assert plan.purchases == ()
    assert plan.fuel_cost == 0
    assert plan.end_fuel_miles == 50
    assert plan.gallons_burned == 45


def test_rounding_never_stretches_the_range():
    # 500.3 miles on 500 miles of fuel is impossible, even though it rounds to 500.
    with pytest.raises(InfeasiblePlanError):
        plan_fuel_stops([], [], 500.3, start_fuel_miles=500)
    # A gap of 500.6 miles between stations must not slip through as "501 - 0.4".
    with pytest.raises(InfeasiblePlanError):
        plan_fuel_stops([0.4, 501.0], [3.0, 3.0], 900, start_fuel_miles=0.4)


def test_fractional_start_fuel_just_covering_the_trip_needs_no_stop():
    plan = plan_fuel_stops([], [], 499.6, start_fuel_miles=499.9)
    assert plan.purchases == ()
    assert plan.end_fuel_miles == pytest.approx(0.3)


def test_detour_fuel_is_bought_and_counted():
    # Station 300 miles in, 4 miles off the route: the vehicle drives 8 extra miles.
    plan = plan_fuel_stops([300], [3.0], 600, detour_miles=[4.0])
    (stop,) = plan.purchases
    assert stop.detour_miles == 4.0
    assert stop.gallons == pytest.approx((100 + 8) / 10)
    assert stop.fuel_on_arrival_miles == 200 - 4
    assert plan.detour_miles == 8.0
    assert plan.gallons_burned == pytest.approx(60.8)


def test_unreachable_detour_is_avoided_or_infeasible():
    # Arriving at the junction with 3 miles left cannot reach a station 4 miles off the route.
    with pytest.raises(InfeasiblePlanError, match="too far off the route"):
        plan_fuel_stops([497], [3.0], 900, detour_miles=[4.0])
    # ...but an on-route station slightly earlier is used instead.
    plan = plan_fuel_stops([490, 497], [3.5, 3.0], 900, detour_miles=[0.0, 4.0])
    assert plan.purchases[0].mile_marker == 490


def test_detour_makes_a_nearer_station_competitive():
    # Same price; the off-route station costs 10 extra miles of fuel, so the on-route one wins.
    plan = plan_fuel_stops([300, 301], [3.0, 3.0], 700, detour_miles=[5.0, 0.0], stop_penalty=0)
    assert [p.candidate for p in plan.purchases] == [1]


def test_rounding_never_overfills_the_tank():
    plan = plan_fuel_stops([0.3, 400.2], [3.0, 3.5], 900, start_fuel_miles=1.5)  # fills up at mile 0.3
    assert plan.purchases[0].fuel_on_departure_miles <= 500
    assert plan.end_fuel_miles >= 0


def test_detour_validation():
    with pytest.raises(ValueError, match="detour_miles"):
        plan_fuel_stops([100], [3.0], 600, detour_miles=[-1.0])
    with pytest.raises(ValueError, match="detour_miles"):
        plan_fuel_stops([100], [3.0], 600, detour_miles=[1.0, 2.0])


def test_single_top_up_buys_only_what_is_needed():
    plan = plan_fuel_stops([300], [3.0], 600)
    (stop,) = plan.purchases
    assert (stop.mile_marker, stop.gallons, stop.cost) == (300, 10.0, 30.0)
    assert (stop.fuel_on_arrival_miles, stop.fuel_on_departure_miles) == (200, 300)
    assert plan.end_fuel_miles == 0


def test_buys_just_enough_to_reach_a_cheaper_station():
    plan = plan_fuel_stops([100, 450], [4.0, 3.0], 900, start_fuel_miles=200)
    assert [(p.mile_marker, p.gallons) for p in plan.purchases] == [(100, 25.0), (450, 45.0)]
    assert plan.fuel_cost == pytest.approx(25 * 4 + 45 * 3)


def test_fills_up_at_a_cheap_station_before_an_expensive_stretch():
    plan = plan_fuel_stops([100, 500], [2.0, 5.0], 1000, start_fuel_miles=100)
    assert [(p.mile_marker, p.gallons) for p in plan.purchases] == [(100, 50.0), (500, 40.0)]
    assert plan.fuel_cost == pytest.approx(50 * 2 + 40 * 5)


def test_stop_penalty_trades_cents_for_fewer_stops():
    markers, prices = [480, 500, 510], [3.50, 3.40, 3.00]
    cheapest = plan_fuel_stops(markers, prices, 990, stop_penalty=0)
    assert [p.mile_marker for p in cheapest.purchases] == [500, 510]
    assert cheapest.fuel_cost == pytest.approx(1 * 3.40 + 48 * 3.00)

    practical = plan_fuel_stops(markers, prices, 990, stop_penalty=25)
    assert [(p.mile_marker, p.gallons) for p in practical.purchases] == [(500, 49.0)]
    assert practical.objective == pytest.approx(49 * 3.40 + 25)


def test_empty_start_requires_a_station_at_the_origin():
    plan = plan_fuel_stops([0, 300], [3.0, 3.5], 400, start_fuel_miles=0)
    assert [(p.mile_marker, p.gallons) for p in plan.purchases] == [(0, 40.0)]


def test_far_off_route_station_does_not_hide_an_on_route_one_in_the_same_mile():
    # Regression (adversarial review): A is 1 cent cheaper but 4.9 miles off the route.
    markers, prices, detours = [100.2, 100.4], [3.00, 3.01], [4.9, 0.0]
    plan = plan_fuel_stops(markers, prices, 550, detour_miles=detours)
    assert [p.candidate for p in plan.purchases] == [1]
    # With only 3 miles of fuel left on arrival, A is unreachable but B still works.
    plan = plan_fuel_stops(markers, prices, 550, detour_miles=detours, start_fuel_miles=103.2)
    assert [p.candidate for p in plan.purchases][:1] == [1]


def test_cheapest_station_in_the_same_mile_wins():
    plan = plan_fuel_stops([300.2, 299.9, 300.1], [3.2, 3.1, 3.0], 600)
    assert [p.candidate for p in plan.purchases] == [2]


def test_markers_outside_the_route_are_clipped_or_ignored():
    # -2 (just behind the start) counts as mile 0; 700 is past the destination and is ignored
    # even though it is the cheapest station.
    plan = plan_fuel_stops([-2.0, 700.0], [3.0, 1.0], 450, start_fuel_miles=0)
    (stop,) = plan.purchases
    assert (stop.candidate, stop.gallons, stop.fuel_on_arrival_miles) == (0, 45.0, 0)


def test_station_at_or_after_destination_is_never_used():
    with pytest.raises(InfeasiblePlanError):
        plan_fuel_stops([600.0], [1.0], 600, start_fuel_miles=100)


def test_fractional_positions_and_custom_resolution():
    plan = plan_fuel_stops([250.4], [3.0], 600.6, resolution_miles=0.1)
    (stop,) = plan.purchases
    assert stop.gallons == pytest.approx(10.06, abs=1e-9)
    assert plan.end_fuel_miles == pytest.approx(0.0, abs=1e-9)


def test_custom_mpg_and_tank():
    plan = plan_fuel_stops([200], [4.0], 400, tank_range_miles=300, mpg=6.0)
    (stop,) = plan.purchases
    assert stop.gallons == pytest.approx(100 / 6)
    assert plan.gallons_burned == pytest.approx(400 / 6)


@pytest.mark.parametrize(
    ("markers", "start_fuel", "total", "gap"),
    [
        ([100, 700], 500, 1000, (100, 700)),  # mid-route gap
        ([100, 400], 500, 1000, (400, 1000)),  # last station too far from destination
        ([80], 50, 400, (0, 80)),  # cannot reach the first station
        ([], 100, 400, (0, 400)),  # no stations at all
    ],
)
def test_infeasible_trips_report_the_gap(markers, start_fuel, total, gap):
    with pytest.raises(InfeasiblePlanError) as excinfo:
        plan_fuel_stops(markers, [3.0] * len(markers), total, start_fuel_miles=start_fuel)
    assert (excinfo.value.gap_start_mile, excinfo.value.gap_end_mile) == gap


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"mile_markers": [1, 2], "prices_per_gallon": [3.0]}, "same length"),
        ({"total_miles": -1}, "non-negative"),
        ({"total_miles": float("nan")}, "non-negative"),
        ({"tank_range_miles": 0}, "positive"),
        ({"mpg": 0}, "positive"),
        ({"start_fuel_miles": 600}, "between 0"),
        ({"stop_penalty": -1}, "non-negative"),
        ({"prices_per_gallon": [0.0]}, "positive finite"),
        ({"mile_markers": [float("inf")]}, "finite"),
    ],
)
def test_input_validation(kwargs, message):
    args = {"mile_markers": [100], "prices_per_gallon": [3.0], "total_miles": 600} | kwargs
    with pytest.raises(ValueError, match=message):
        plan_fuel_stops(**args)


# --- Property tests -------------------------------------------------------------------------------
@st.composite
def instances(draw, max_stations=7):
    total = draw(st.integers(1, 300))
    tank = draw(st.integers(10, 120))
    start_fuel = draw(st.integers(0, tank))
    n = draw(st.integers(0, max_stations))
    positions = draw(st.lists(st.integers(0, total), min_size=n, max_size=n))
    prices = draw(st.lists(st.integers(250, 500).map(lambda c: c / 100), min_size=n, max_size=n))
    return positions, prices, total, tank, start_fuel


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(instances())
def test_zero_penalty_matches_linear_programming_optimum(instance):
    positions, prices, total, tank, start_fuel = instance
    expected = lp_min_cost(positions, prices, total, tank, start_fuel, mpg=10)
    if expected is None:
        with pytest.raises(InfeasiblePlanError):
            plan_fuel_stops(positions, prices, total, tank_range_miles=tank, start_fuel_miles=start_fuel)
        return
    plan = plan_fuel_stops(positions, prices, total, tank_range_miles=tank, start_fuel_miles=start_fuel)
    assert plan.fuel_cost == pytest.approx(expected, abs=1e-6)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(instances(max_stations=6), st.sampled_from([0.5, 2.0, 10.0]))
def test_stop_penalty_matches_brute_force(instance, penalty):
    positions, prices, total, tank, start_fuel = instance
    expected = brute_force_objective(positions, prices, total, tank, start_fuel, mpg=10, penalty=penalty)
    if expected is None:
        with pytest.raises(InfeasiblePlanError):
            plan_fuel_stops(positions, prices, total, tank_range_miles=tank, start_fuel_miles=start_fuel)
        return
    plan = plan_fuel_stops(
        positions, prices, total, tank_range_miles=tank, start_fuel_miles=start_fuel, stop_penalty=penalty
    )
    assert plan.objective == pytest.approx(expected, abs=1e-6)


@settings(max_examples=150, deadline=None)
@given(
    st.floats(500, 3000),
    st.lists(st.tuples(st.floats(0, 3000), st.floats(2.5, 5.0), st.floats(0, 5)), min_size=1, max_size=80),
    st.sampled_from([0.0, 10.0]),
    st.floats(0.0, 1.0),
)
def test_plans_never_run_dry_or_overfill(total, stations, penalty, start_fraction):
    positions = [min(pos, total) for pos, _, _ in stations]
    prices = [price for _, price, _ in stations]
    detours = [detour for _, _, detour in stations]
    try:
        plan = plan_fuel_stops(
            positions, prices, total, start_fuel_miles=500 * start_fraction, stop_penalty=penalty, detour_miles=detours
        )
    except InfeasiblePlanError:
        return
    low, high = simulate(plan, tank=500)
    assert low >= -1e-6  # real (unrounded) fuel never goes negative
    assert high <= 500 + 1e-6  # and the tank is never overfilled
    assert plan.gallons_purchased + plan.start_fuel_miles / 10 == pytest.approx(
        plan.gallons_burned + plan.end_fuel_miles / 10, abs=0.3
    )
    assert all(p.gallons > 0 for p in plan.purchases)
    assert [p.mile_marker for p in plan.purchases] == sorted(p.mile_marker for p in plan.purchases)


def lp_with_detours(positions, prices, detours, total, tank, start_fuel, mpg, subset):
    """Cheapest purchases when stopping at exactly ``subset`` (each stop costs its 2d detour)."""
    stops = sorted(subset, key=lambda i: positions[i])
    m = len(stops)
    if m == 0:
        return 0.0 if start_fuel >= total else None
    a_ub, b_ub = [], []
    for j, i in enumerate(stops):
        burned_before = positions[i] + sum(2 * detours[k] for k in stops[:j]) + detours[i]
        arrive = np.zeros(m)
        arrive[:j] = -1  # fuel on reaching station i >= 0
        a_ub.append(arrive)
        b_ub.append(start_fuel - burned_before)
        depart = np.zeros(m)
        depart[: j + 1] = 1  # fuel after buying at station i <= tank
        a_ub.append(depart)
        b_ub.append(tank - start_fuel + burned_before)
    a_ub.append(-np.ones(m))
    b_ub.append(start_fuel - total - sum(2 * detours[k] for k in stops))
    cost = np.array([prices[i] for i in stops]) / mpg
    result = linprog(cost, A_ub=np.array(a_ub), b_ub=np.array(b_ub), bounds=[(0, None)] * m, method="highs")
    return float(result.fun) if result.success else None


@settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(instances(max_stations=6), st.sampled_from([0.0, 2.0, 10.0]), st.data())
def test_detour_aware_plan_matches_brute_force(instance, penalty, data):
    positions, prices, total, tank, start_fuel = instance
    detours = data.draw(st.lists(st.integers(0, 5), min_size=len(positions), max_size=len(positions)))
    best = None
    for size in range(len(positions) + 1):
        for subset in combinations(range(len(positions)), size):
            cost = lp_with_detours(positions, prices, detours, total, tank, start_fuel, 10, subset)
            if cost is not None:
                best = cost + penalty * size if best is None else min(best, cost + penalty * size)
    kwargs = {
        "tank_range_miles": tank,
        "start_fuel_miles": start_fuel,
        "stop_penalty": penalty,
        "detour_miles": detours,
    }
    if best is None:
        with pytest.raises(InfeasiblePlanError):
            plan_fuel_stops(positions, prices, total, **kwargs)
        return
    plan = plan_fuel_stops(positions, prices, total, **kwargs)
    assert plan.objective == pytest.approx(best, abs=1e-6)
