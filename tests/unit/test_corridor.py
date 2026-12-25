import numpy as np
import pytest

from core.corridor import match_stations
from core.geo import MILES_PER_DEGREE_LAT, to_unit_vectors
from core.geometry import cumulative_miles

# A straight east-west route along the 40th parallel from -100 to -98 (~106 miles),
# given only by its two endpoints: matching must not depend on vertex density.
ROUTE = np.array([[40.0, -100.0], [40.0, -98.0]])
ROUTE_MILES = float(cumulative_miles(ROUTE)[-1])
NORTH_ONE_MILE = 1 / MILES_PER_DEGREE_LAT


def stations(*coords):
    arr = np.array(coords, dtype=float)
    return arr[:, 0], arr[:, 1]


def test_matches_stations_within_corridor_and_orders_by_mile_marker():
    lat, lon = stations(
        (40.0 + 2 * NORTH_ONE_MILE, -98.5),  # 2 mi off, ~79 mi along
        (40.0 - 1 * NORTH_ONE_MILE, -99.5),  # 1 mi off, ~26 mi along
        (40.0 + 9 * NORTH_ONE_MILE, -99.0),  # 9 mi off: outside a 5 mi corridor
        (35.0, -99.0),  # far away
    )
    match = match_stations(ROUTE, ROUTE_MILES, lat, lon, corridor_miles=5)
    assert list(match.station_rows) == [1, 0]
    assert len(match) == 2
    np.testing.assert_allclose(match.offsets_miles, [1.0, 2.0], atol=0.05)
    assert match.mile_markers[0] == pytest.approx(ROUTE_MILES / 4, abs=0.5)
    assert match.mile_markers[1] == pytest.approx(ROUTE_MILES * 3 / 4, abs=0.5)


def test_mile_markers_are_rescaled_to_road_distance():
    lat, lon = stations((40.0, -98.0))
    match = match_stations(ROUTE, 150.0, lat, lon, corridor_miles=1)  # roads are longer than lines
    assert match.mile_markers[0] == pytest.approx(150.0)


def test_precomputed_xyz_gives_same_result():
    lat, lon = stations((40.01, -99.2), (40.02, -98.7))
    plain = match_stations(ROUTE, ROUTE_MILES, lat, lon, 3)
    fast = match_stations(ROUTE, ROUTE_MILES, lat, lon, 3, station_xyz=to_unit_vectors(lat, lon))
    np.testing.assert_array_equal(plain.station_rows, fast.station_rows)
    np.testing.assert_allclose(plain.mile_markers, fast.mile_markers)


def test_ties_on_mile_marker_are_deterministic():
    lat, lon = stations((40.01, -99.0), (39.99, -99.0))
    match = match_stations(ROUTE, ROUTE_MILES, lat, lon, 3)
    assert list(match.station_rows) == [0, 1]


@pytest.mark.parametrize(
    ("route", "lat", "lon"),
    [
        (np.empty((0, 2)), np.array([40.0]), np.array([-99.0])),
        (ROUTE, np.array([]), np.array([])),
        (ROUTE, np.array([10.0]), np.array([-99.0])),  # outside bounding box
    ],
)
def test_empty_results(route, lat, lon):
    match = match_stations(route, 100.0, lat, lon, 5)
    assert len(match) == 0


def test_inside_bbox_but_outside_corridor():
    # Route bends, so the bounding box contains a point far from both legs.
    route = np.array([[40.0, -100.0], [40.0, -98.0], [42.0, -98.0]])
    lat, lon = stations((41.5, -99.5))
    assert len(match_stations(route, 300.0, lat, lon, 5)) == 0
