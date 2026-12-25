import numpy as np
import pytest

from core.geo import haversine_miles
from core.geometry import cumulative_miles, densify, simplify


def test_simplify_collapses_collinear_points():
    line = np.column_stack((np.linspace(30, 31, 50), np.full(50, -100.0)))
    simplified = simplify(line, tolerance_m=10)
    np.testing.assert_allclose(simplified, line[[0, -1]])


def test_simplify_keeps_corners_and_endpoints():
    line = np.array([[30.0, -100.0], [30.0, -99.5], [30.0, -99.0], [30.5, -99.0], [31.0, -99.0]])
    simplified = simplify(line, tolerance_m=50)
    np.testing.assert_allclose(simplified, [[30.0, -100.0], [30.0, -99.0], [31.0, -99.0]])


def test_simplify_handles_closed_loops():
    # start == end: the base "segment" has zero length, so distances are measured to the point.
    loop = np.array([[30.0, -100.0], [30.1, -100.0], [30.1, -99.9], [30.0, -100.0]])
    np.testing.assert_array_equal(simplify(loop, tolerance_m=50), loop)  # both ~11-15 km corners kept
    np.testing.assert_array_equal(simplify(loop, tolerance_m=20_000), loop[[0, -1]])


@pytest.mark.parametrize("tolerance", [0, -1])
def test_simplify_with_non_positive_tolerance_is_identity(tolerance):
    line = np.array([[30.0, -100.0], [30.001, -100.0], [30.002, -100.0]])
    np.testing.assert_array_equal(simplify(line, tolerance), line)


def test_simplify_short_inputs_are_returned_as_is():
    two = np.array([[30.0, -100.0], [31.0, -100.0]])
    np.testing.assert_array_equal(simplify(two, 100), two)


def test_cumulative_miles():
    pts = np.array([[0.0, 0.0], [0.0, 1.0], [0.0, 2.0]])
    np.testing.assert_allclose(cumulative_miles(pts), [0, 69.0934, 138.1868], atol=1e-3)
    assert cumulative_miles(np.empty((0, 2))).size == 0


def test_densify_respects_spacing_and_preserves_geometry():
    pts = np.array([[40.0, -100.0], [40.0, -99.0], [40.5, -99.0]])
    dense, cum = densify(pts, max_spacing_miles=0.5)
    assert np.all(np.diff(cum) <= 0.5 + 1e-9)
    np.testing.assert_allclose(dense[0], pts[0])
    np.testing.assert_allclose(dense[-1], pts[-1])
    assert cum[-1] == pytest.approx(cumulative_miles(pts)[-1])
    # interpolated vertices stay on the original straight segments
    first_leg = dense[: np.searchsorted(cum, cumulative_miles(pts)[1])]
    np.testing.assert_allclose(first_leg[:, 0], 40.0)


def test_densify_cumulative_matches_vertex_distances():
    # Interpolation is linear in lat/lon, so on a 130-mile diagonal the path drifts ~0.4% from
    # the great circle; simplified road segments are far shorter, and markers get rescaled anyway.
    pts = np.array([[35.0, -110.0], [36.0, -108.0]])
    dense, cum = densify(pts, max_spacing_miles=3.0)
    measured = np.concatenate(([0], np.cumsum(haversine_miles(*dense[:-1].T, *dense[1:].T))))
    np.testing.assert_allclose(cum, measured, rtol=5e-3)
    assert np.all(np.diff(cum) > 0)


def test_densify_single_point_and_invalid_spacing():
    one = np.array([[40.0, -100.0]])
    dense, cum = densify(one, 1.0)
    np.testing.assert_array_equal(dense, one)
    np.testing.assert_array_equal(cum, [0.0])
    with pytest.raises(ValueError, match="positive"):
        densify(one, 0)
