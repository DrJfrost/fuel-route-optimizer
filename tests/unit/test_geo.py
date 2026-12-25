import numpy as np
import pytest

from core.geo import LatLon, chord_to_miles, haversine_miles, miles_to_chord, to_unit_vectors


def test_haversine_known_distance_nyc_to_la():
    # Great-circle distance New York City -> Los Angeles is ~2,445 miles.
    assert haversine_miles(40.7128, -74.0060, 34.0522, -118.2437) == pytest.approx(2445, abs=5)


def test_haversine_is_vectorised_and_zero_on_identity():
    d = haversine_miles([0, 10], [0, 10], [0, 10], [1, 10])
    assert d[0] == pytest.approx(69.05, abs=0.05)
    assert d[1] == 0


def test_unit_vectors_have_unit_length():
    xyz = to_unit_vectors([0, 45, -89.9], [0, 120, -179])
    np.testing.assert_allclose(np.linalg.norm(xyz, axis=1), 1.0)


@pytest.mark.parametrize("miles", [0.0, 0.5, 5.0, 25.0, 1000.0])
def test_chord_round_trip(miles):
    assert chord_to_miles(miles_to_chord(miles)) == pytest.approx(miles)


def test_chord_matches_unit_vector_distance():
    a, b = to_unit_vectors([40.0, 40.1], [-100.0, -100.0])
    assert float(chord_to_miles(np.linalg.norm(a - b))) == pytest.approx(
        float(haversine_miles(40.0, -100.0, 40.1, -100.0)), rel=1e-9
    )


@pytest.mark.parametrize(("lat", "lon"), [(91, 0), (-91, 0), (0, 181), (0, -180.5)])
def test_latlon_rejects_out_of_range(lat, lon):
    with pytest.raises(ValueError, match="out of range"):
        LatLon(lat, lon)
