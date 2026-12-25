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

Exactness: with positions rounded to the unit grid, the purchase LP has an interval
(consecutive-ones) constraint matrix, which is totally unimodular, so restricting purchases to
whole units loses nothing. For ``stop_penalty == 0`` the result equals the LP optimum; the test
suite checks this against ``scipy.optimize.linprog`` and against brute force for penalties.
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
    fuel_on_arrival_miles: float
    fuel_on_departure_miles: float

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
    def gallons_burned(self) -> float:
        return self.total_miles / self.mpg

    @property
    def objective(self) -> float:
        return self.fuel_cost + self.stop_penalty * len(self.purchases)


def plan_fuel_stops(
    mile_markers: ArrayLike,
    prices_per_gallon: ArrayLike,
    total_miles: float,
    *,
    tank_range_miles: float = 500.0,
    mpg: float = 10.0,
    start_fuel_miles: float | None = None,
    stop_penalty: float = 0.0,
    resolution_miles: float = 1.0,
) -> FuelPlan:
    """Return the cheapest refuelling plan (see module docstring).

    ``start_fuel_miles`` defaults to a full tank. Raises :class:`InfeasiblePlanError` when a gap
    between consecutive fuel opportunities exceeds what the tank can cover.
    """
    markers = np.asarray(mile_markers, dtype=np.float64).ravel()
    prices = np.asarray(prices_per_gallon, dtype=np.float64).ravel()
    start_fuel = tank_range_miles if start_fuel_miles is None else float(start_fuel_miles)
    _validate(markers, prices, total_miles, tank_range_miles, mpg, start_fuel, stop_penalty, resolution_miles)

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
    fuel0 = int(np.floor(start_fuel / resolution_miles + _EPS))
    dest = int(np.rint(total_miles / resolution_miles))
    if fuel0 >= dest:  # within one grid unit of the start fuel: no stop needed
        return plan((), max(0.0, start_fuel - total_miles))

    # Snap stations to the unit grid; keep only the cheapest station per grid cell and drop
    # anything at/after the destination (fuel bought there is never useful).
    units = np.rint(np.clip(markers, 0.0, total_miles) / resolution_miles).astype(np.int64)
    order = np.lexsort((np.arange(units.size), prices, units))
    units, cand = units[order], order
    first_in_cell = np.concatenate(([True], units[1:] != units[:-1])) if units.size else np.empty(0, bool)
    keep = first_in_cell & (units < dest)
    cand, x = cand[keep], units[keep]
    cost_per_unit = prices[cand] * (resolution_miles / mpg)

    _check_reachability(x, cand, markers, fuel0, tank, dest, total_miles, resolution_miles, start_fuel)

    n = x.size
    levels = np.arange(tank + 1)
    back = np.empty((n, tank + 1), dtype=np.int32)  # fuel level before buying, per level after
    arr = np.full(tank + 1, np.inf)
    arr[fuel0 - x[0]] = 0.0

    for k in range(n):
        shifted = arr - levels * cost_per_unit[k]
        prefix_min = np.minimum.accumulate(shifted)
        prefix_arg = np.maximum.accumulate(np.where(shifted <= prefix_min, levels, 0))

        buy = np.full(tank + 1, np.inf)
        buy[1:] = prefix_min[:-1] + stop_penalty + levels[1:] * cost_per_unit[k]
        take = buy < arr - _EPS
        after = np.where(take, buy, arr)
        back[k] = np.where(take, np.concatenate(([0], prefix_arg[:-1])), levels)

        leg = (x[k + 1] if k + 1 < n else dest) - x[k]
        arr = np.full(tank + 1, np.inf)
        arr[: tank + 1 - leg] = after[leg:]

    end_level = int(np.argmin(arr))
    if not np.isfinite(arr[end_level]):  # pragma: no cover - guarded by _check_reachability
        msg = "No feasible refuelling plan exists for this route"
        raise InfeasiblePlanError(msg, gap_start_mile=0.0, gap_end_mile=float(total_miles))

    purchases: list[Purchase] = []
    level = end_level
    for k in range(n - 1, -1, -1):
        leg = int((x[k + 1] if k + 1 < n else dest) - x[k])
        level_after = level + leg
        level_before = int(back[k, level_after])
        if level_after > level_before:
            row = int(cand[k])
            purchases.append(
                Purchase(
                    candidate=row,
                    mile_marker=float(markers[row]),
                    price_per_gallon=float(prices[row]),
                    gallons=(level_after - level_before) * resolution_miles / mpg,
                    fuel_on_arrival_miles=level_before * resolution_miles,
                    fuel_on_departure_miles=level_after * resolution_miles,
                )
            )
        level = level_before
    purchases.reverse()
    return plan(tuple(purchases), end_level * resolution_miles)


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
