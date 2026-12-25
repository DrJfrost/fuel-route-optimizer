"""Choose where to refuel, and how much to buy, along a fixed route.

Problem
-------
A vehicle drives ``total_miles`` along a route. Fuel stations sit at known mile markers with
known prices. The tank holds ``tank_range_miles`` worth of fuel and the vehicle starts with
``start_fuel_miles``. Choose stops and purchase amounts that minimise::

    fuel cost  +  stop_penalty * number_of_stops

subject to never running dry and never overfilling the tank. With ``stop_penalty == 0`` this is
the classic fixed-route "gas station problem" (a linear program); the penalty discourages
economically pointless micro top-ups (stopping to buy 0.6 gal to save a few cents).

Algorithm
---------
Dynamic programming over (station, fuel level), with fuel measured in whole units of
``resolution_miles`` (default 1 mile = 0.1 gal at 10 mpg). Let ``arr[f]`` be the cheapest cost
of arriving at station ``k`` with ``f`` units in the tank. Buying is linear in the amount, so
the best "after buying" table is a prefix minimum::

    after[f'] = min(arr[f'],                                     # don't stop
                    penalty + f'*c_k + min_{f < f'} (arr[f] - f*c_k))   # stop and fill to f'

Driving to the next station shifts the table by the leg length. Each station costs O(R) with
numpy, so the whole plan is O(n * R): ~5 ms for 400 stations and a 500-mile tank.

Detours: stations are matched within a corridor, so stopping at one ``d`` miles off the route
means driving ``d`` there and ``d`` back. A stop is only possible when arriving with ``>= d``
in the tank, and the fuel for the round trip is bought and paid for like any other fuel.

Safety: station positions, detours and the destination are rounded *up* to the grid and the
start fuel *down*, so grid fuel levels never exceed the real ones. The chosen stops are then
replayed with real distances, buying only "grid target level - real level on arrival": the
vehicle can never run dry, never holds more than a full tank, and rounding never costs money.

Exactness: on grid-aligned inputs the purchase LP has an interval (consecutive-ones) constraint
matrix, which is totally unimodular, so restricting purchases to whole units loses nothing. For
``stop_penalty == 0`` the result equals the LP optimum; the test suite checks this against
``scipy.optimize.linprog`` and against brute force for penalties.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike

_EPS = 1e-9


class InfeasiblePlanError(ValueError):
    """No sequence of fuel stops can complete the trip (a gap is longer than the range)."""

    def __init__(self, message: str, *, gap_start_mile: float, gap_end_mile: float) -> None:
        super().__init__(message)
        self.gap_start_mile = gap_start_mile
        self.gap_end_mile = gap_end_mile


@dataclass(frozen=True, slots=True)
class Purchase:
    """One fuel stop. ``candidate`` indexes the arrays passed to :func:`plan_fuel_stops`."""

    candidate: int
    mile_marker: float
    price_per_gallon: float
    gallons: float
    fuel_on_arrival_miles: float  # in the tank on reaching the station (after the detour there)
    fuel_on_departure_miles: float  # in the tank when leaving the station
    detour_miles: float = 0.0  # one way, route -> station

    @property
    def cost(self) -> float:
        return self.gallons * self.price_per_gallon


@dataclass(frozen=True, slots=True)
class FuelPlan:
    purchases: tuple[Purchase, ...]
    total_miles: float
    mpg: float
    tank_range_miles: float
    start_fuel_miles: float
    end_fuel_miles: float
    stop_penalty: float

    @property
    def fuel_cost(self) -> float:
        return sum(p.cost for p in self.purchases)

    @property
    def gallons_purchased(self) -> float:
        return sum(p.gallons for p in self.purchases)

    @property
    def detour_miles(self) -> float:
        """Extra miles driven to reach stations off the route and back."""
        return 2 * sum(p.detour_miles for p in self.purchases)

    @property
    def gallons_burned(self) -> float:
        return (self.total_miles + self.detour_miles) / self.mpg

    @property
    def objective(self) -> float:
        return self.fuel_cost + self.stop_penalty * len(self.purchases)


def plan_fuel_stops(  # noqa: PLR0915 - one cohesive DP; splitting it hurts readability
    mile_markers: ArrayLike,
    prices_per_gallon: ArrayLike,
    total_miles: float,
    *,
    tank_range_miles: float = 500.0,
    mpg: float = 10.0,
    start_fuel_miles: float | None = None,
    stop_penalty: float = 0.0,
    detour_miles: ArrayLike | None = None,
    resolution_miles: float = 1.0,
) -> FuelPlan:
    """Return the cheapest refuelling plan (see module docstring).

    ``start_fuel_miles`` defaults to a full tank; ``detour_miles`` is each station's one-way
    distance from the route (default 0). Raises :class:`InfeasiblePlanError` when no plan exists.
    """
    markers = np.asarray(mile_markers, dtype=np.float64).ravel()
    prices = np.asarray(prices_per_gallon, dtype=np.float64).ravel()
    detours = np.zeros_like(markers) if detour_miles is None else np.asarray(detour_miles, dtype=np.float64).ravel()
    start_fuel = tank_range_miles if start_fuel_miles is None else float(start_fuel_miles)
    _validate(markers, prices, total_miles, tank_range_miles, mpg, start_fuel, stop_penalty, resolution_miles)
    if detours.shape != markers.shape or not np.all(np.isfinite(detours)) or (detours.size and detours.min() < 0):
        msg = "detour_miles must be non-negative, finite and match mile_markers"
        raise ValueError(msg)

    def plan(purchases: tuple[Purchase, ...], end_fuel: float) -> FuelPlan:
        return FuelPlan(
            purchases=purchases,
            total_miles=float(total_miles),
            mpg=float(mpg),
            tank_range_miles=float(tank_range_miles),
            start_fuel_miles=start_fuel,
            end_fuel_miles=end_fuel,
            stop_penalty=float(stop_penalty),
        )

    if start_fuel + _EPS >= total_miles:
        return plan((), start_fuel - total_miles)

    tank = int(np.floor(tank_range_miles / resolution_miles + _EPS))
    fuel0 = int(np.floor(start_fuel / resolution_miles + _EPS))  # round down: never overstate fuel
    dest = int(np.ceil(total_miles / resolution_miles - _EPS))  # round up: never understate distance

    # Snap stations up to the grid and drop anything at/after the destination (fuel bought there
    # is never useful). Stations that are identical on the grid (same cell, same detour) are
    # interchangeable, so only the cheapest of each is kept.
    clipped = np.clip(markers, 0.0, total_miles)
    all_units = np.ceil(clipped / resolution_miles - _EPS).astype(np.int64)
    all_detours = np.ceil(detours / resolution_miles - _EPS).astype(np.int64)
    order = np.lexsort((np.arange(all_units.size), prices, all_detours, all_units))
    units, det = all_units[order], all_detours[order]
    first = np.ones(units.size, dtype=bool)
    first[1:] = (units[1:] != units[:-1]) | (det[1:] != det[:-1])
    keep = first & (units < dest)
    cand, x, detour_units = order[keep], units[keep], det[keep]
    by_real_mile = np.lexsort((cand, clipped[cand], x))  # visit order = real order within a cell
    cand, x, detour_units = cand[by_real_mile], x[by_real_mile], detour_units[by_real_mile]
    cost_per_unit = prices[cand] * (resolution_miles / mpg)
    # A station rounded up to grid cell x sits ``ahead`` miles before it; filling to grid level L
    # means holding L + ahead at the real station, so cap L to keep that within the tank.
    ahead = x * resolution_miles - clipped[cand]
    fill_cap = tank - np.ceil(ahead / resolution_miles - _EPS).astype(np.int64)

    _check_reachability(x, cand, markers, fuel0, tank, dest, total_miles, resolution_miles, start_fuel)

    n = x.size
    levels = np.arange(tank + 1)
    took = np.zeros((n, tank + 1), dtype=bool)
    back = np.empty((n, tank + 1), dtype=np.int32)  # on-route level before the stop, per level after
    arr = np.full(tank + 1, np.inf)
    arr[fuel0 - x[0]] = 0.0

    for k in range(n):
        d = int(detour_units[k])
        # Stopping: arrive on route with f >= d, reach the station with f - d, fill to g' and
        # return to the route with h = g' - d. Cost = arr[f] + penalty + (h + 2d - f) * c, so
        # the best f for each h is a prefix minimum of arr[f] - f*c over d <= f < h + 2d.
        shifted = arr - levels * cost_per_unit[k]
        shifted[:d] = np.inf
        prefix_min = np.minimum.accumulate(shifted)
        prefix_arg = np.maximum.accumulate(np.where(shifted <= prefix_min, levels, 0))
        last_f = np.clip(levels + 2 * d - 1, 0, tank)
        valid = (levels + 2 * d - 1 >= 0) & (levels + d <= fill_cap[k])

        buy = np.full(tank + 1, np.inf)
        buy[valid] = stop_penalty + (levels[valid] + 2 * d) * cost_per_unit[k] + prefix_min[last_f[valid]]
        take = buy < arr - _EPS
        took[k] = take
        back[k] = np.where(take, prefix_arg[last_f], levels)
        after = np.where(take, buy, arr)

        leg = (x[k + 1] if k + 1 < n else dest) - x[k]
        arr = np.full(tank + 1, np.inf)
        arr[: tank + 1 - leg] = after[leg:]

    end_level = int(np.argmin(arr))
    if not np.isfinite(arr[end_level]):
        msg = (
            "No feasible refuelling plan: the stations within reach are too far off the route to "
            "get to with the fuel available."
        )
        raise InfeasiblePlanError(msg, gap_start_mile=0.0, gap_end_mile=float(total_miles))

    # Backtrack the chosen stops and their grid fill targets (level in the tank at the station).
    stops: list[tuple[int, float]] = []
    level = end_level
    for k in range(n - 1, -1, -1):
        leg = int((x[k + 1] if k + 1 < n else dest) - x[k])
        level_after = level + leg
        if took[k, level_after]:
            stops.append((int(cand[k]), (level_after + int(detour_units[k])) * resolution_miles + float(ahead[k])))
            level = int(back[k, level_after])
        else:
            level = level_after
    stops.reverse()

    # Replay with real distances: buy only what reaches the grid target.
    purchases: list[Purchase] = []
    fuel, mile = start_fuel, 0.0
    for row, target in stops:
        fuel -= clipped[row] - mile + detours[row]
        bought = max(0.0, target - fuel)
        if bought > _EPS:
            purchases.append(
                Purchase(
                    candidate=row,
                    mile_marker=float(markers[row]),
                    price_per_gallon=float(prices[row]),
                    gallons=bought / mpg,
                    fuel_on_arrival_miles=fuel,
                    fuel_on_departure_miles=fuel + bought,
                    detour_miles=float(detours[row]),
                )
            )
            fuel += bought
        fuel -= detours[row]
        mile = float(clipped[row])
    return plan(tuple(purchases), fuel - (total_miles - mile))


def _validate(
    markers: np.ndarray,
    prices: np.ndarray,
    total_miles: float,
    tank_range_miles: float,
    mpg: float,
    start_fuel: float,
    stop_penalty: float,
    resolution_miles: float,
) -> None:
    if markers.shape != prices.shape:
        msg = "mile_markers and prices_per_gallon must have the same length"
        raise ValueError(msg)
    if not np.isfinite(total_miles) or total_miles < 0:
        msg = "total_miles must be a non-negative number"
        raise ValueError(msg)
    if tank_range_miles <= 0 or mpg <= 0 or resolution_miles <= 0:
        msg = "tank_range_miles, mpg and resolution_miles must be positive"
        raise ValueError(msg)
    if not 0 <= start_fuel <= tank_range_miles + _EPS:
        msg = "start_fuel_miles must be between 0 and tank_range_miles"
        raise ValueError(msg)
    if stop_penalty < 0:
        msg = "stop_penalty must be non-negative"
        raise ValueError(msg)
    if prices.size and (not np.all(np.isfinite(prices)) or prices.min() <= 0):
        msg = "prices must be positive finite numbers"
        raise ValueError(msg)
    if markers.size and not np.all(np.isfinite(markers)):
        msg = "mile markers must be finite"
        raise ValueError(msg)


def _check_reachability(
    x: np.ndarray,
    cand: np.ndarray,
    markers: np.ndarray,
    fuel0: int,
    tank: int,
    dest: int,
    total_miles: float,
    resolution_miles: float,
    start_fuel: float,
) -> None:
    """Raise a descriptive error for the first gap the tank cannot bridge."""

    def real_mile(i: int) -> float:
        return 0.0 if i < 0 else float(markers[cand[i]]) if i < x.size else float(total_miles)

    if x.size == 0 or x[0] > fuel0:
        end = real_mile(0) if x.size else float(total_miles)
        msg = (
            f"Not enough fuel to reach a station: the first fuel opportunity is {end:.0f} miles "
            f"into the route but the vehicle starts with only {start_fuel:.0f} miles of range."
        )
        raise InfeasiblePlanError(msg, gap_start_mile=0.0, gap_end_mile=end)

    gaps = np.diff(np.concatenate((x, [dest])))
    too_long = np.flatnonzero(gaps > tank)
    if too_long.size:
        i = int(too_long[0])
        start, end = real_mile(i), real_mile(i + 1)
        msg = (
            f"No fuel station within the {tank * resolution_miles:.0f}-mile range between mile "
            f"{start:.0f} and mile {end:.0f} of the route."
        )
        raise InfeasiblePlanError(msg, gap_start_mile=start, gap_end_mile=end)
