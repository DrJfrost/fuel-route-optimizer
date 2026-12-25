import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from core import polyline

# Reference vector from Google's polyline algorithm documentation.
GOOGLE_EXAMPLE = "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
GOOGLE_POINTS = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]


def test_decode_google_reference_vector():
    np.testing.assert_allclose(polyline.decode(GOOGLE_EXAMPLE, precision=5), GOOGLE_POINTS)


def test_encode_google_reference_vector():
    assert polyline.encode(GOOGLE_POINTS, precision=5) == GOOGLE_EXAMPLE


def test_empty_input_round_trips():
    assert polyline.decode("").shape == (0, 2)
    assert polyline.encode([]) == ""


def test_precision_six_uses_more_digits():
    encoded = polyline.encode([(40.7128, -74.006)], precision=6)
    np.testing.assert_allclose(polyline.decode(encoded, precision=6), [(40.7128, -74.006)])
    np.testing.assert_allclose(polyline.decode(encoded, precision=5), [(407.128, -740.06)])


coordinate = st.tuples(st.floats(-90, 90, allow_nan=False), st.floats(-180, 180, allow_nan=False))


@given(st.lists(coordinate, min_size=1, max_size=60), st.sampled_from([5, 6]))
def test_round_trip_property(points, precision):
    decoded = polyline.decode(polyline.encode(points, precision), precision)
    np.testing.assert_allclose(decoded, np.round(np.array(points), precision), atol=10**-precision)


@pytest.mark.parametrize(
    ("encoded", "message"),
    [
        ("_p~iF~ps|U_ulLnnqC_mqNvxq", "truncated"),  # last value has its continuation bit set
        ("_p~iF", "odd number"),
        ("_p~iF ", "outside the valid range"),
        ("café", "non-ASCII"),
        ("~~~~~~~~?", "too long"),
    ],
)
def test_invalid_polylines_raise(encoded, message):
    with pytest.raises(ValueError, match=message):
        polyline.decode(encoded)
