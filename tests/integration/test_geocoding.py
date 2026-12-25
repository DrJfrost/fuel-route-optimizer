import httpx
import pytest

from apps.common.http import ExternalCallLog
from apps.places.services.geocoding import (
    Geocoder,
    LocationNotFound,
    LocationOutsideUSA,
    find_place,
    split_city_region,
)
from apps.places.services.nominatim import NominatimClient
from tests.conftest import make_place

pytestmark = pytest.mark.django_db


@pytest.fixture
def places():
    make_place("New York City", "NY", 40.71427, -74.00597, population=8_804_190)
    make_place("New York", "NY", 40.71427, -74.00597, population=8_804_190, alias_of="New York City")
    make_place("Springfield", "IL", 39.80, -89.64, population=114_000)
    make_place("Springfield", "MO", 37.21, -93.29, population=169_000)
    make_place("Springfield", "MO", 37.0, -93.0, population=10)
    make_place("St. Louis", "MO", 38.627, -90.198, population=279_695)
    make_place("McCalla", "AL", 33.3, -87.0)
    make_place("Toronto", "ON", 43.65, -79.38, population=2_700_000)
    make_place("Imperial Beach", "CA", 32.58, -117.11, population=26_000)
    make_place("El Paso", "TX", 31.76, -106.49, population=678_000)
    make_place("Brownsville", "TX", 25.90, -97.50, population=186_000)


@pytest.fixture
def geocoder():
    return Geocoder(NominatimClient("https://nominatim.test"))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Austin, TX", ("Austin", "TX")),
        ("Austin, Texas", ("Austin", "TX")),
        ("Austin, TX 78701", ("Austin", "TX")),
        ("Austin, TX 78701-1234, USA", ("Austin", "TX")),
        ("Austin TX", ("Austin", "TX")),
        ("Washington, D.C.", ("Washington", "DC")),
        ("Chicago", ("Chicago", None)),
        ("Main St, Springfield", ("Main St, Springfield", None)),
        ("1600 Pennsylvania Ave NW, Washington, DC", ("1600 Pennsylvania Ave NW, Washington", "DC")),
        ("Lake In The Hills", ("Lake In The Hills", None)),
    ],
)
def test_split_city_region(text, expected):
    assert split_city_region(text) == expected


def test_find_place_prefers_largest_population(places):
    assert find_place("Springfield", "MO").population == 169_000
    assert find_place("Springfield", None).region == "MO"
    assert find_place("Saint Louis", "MO").name == "St. Louis"
    assert find_place("Mc Calla", "AL").name == "McCalla"
    assert find_place("Springfield", "TX") is None
    assert find_place("Toronto", None) is None  # Canadian places are never user-facing results
    assert find_place("...", None) is None


def test_resolve_from_gazetteer_needs_no_network(places, geocoder, upstream):
    with ExternalCallLog() as calls:
        location = geocoder.resolve("  new   york,  ny ")
    assert (location.label, location.source) == ("New York, NY", "gazetteer")
    assert (location.point.lat, location.point.lon) == (40.71427, -74.00597)
    assert calls.count() == 0
    assert upstream.count() == 0


def test_resolve_coordinates(places, geocoder):
    location = geocoder.resolve("(40.7128, -74.0060)")
    assert location.source == "coordinates"
    assert location.label == "40.71280, -74.00600 (near New York City, NY)"
    assert geocoder.resolve("32.7157,-117.1611").label.endswith("(near Imperial Beach, CA)")  # San Diego
    assert geocoder.resolve("31.7619,-106.485").source == "coordinates"  # El Paso


@pytest.mark.parametrize(
    "text",
    [
        "43.65,-79.38",  # Toronto: inside the CONUS box, nearest town is Canadian
        "32.5149,-117.0382",  # Tijuana, next to Imperial Beach
        "31.6904,-106.4245",  # Ciudad Juarez, next to El Paso
        "25.8690,-97.5027",  # Matamoros, next to Brownsville
        "25.6866,-100.3161",  # Monterrey
        "25.03,-77.40",  # Nassau, Bahamas: inside the box, no US town nearby
        "38.5 -100.1",  # no gazetteer town within reach in this fixture
        "51.5,-0.12",
        "-33.9,151.2",
    ],
)
def test_coordinates_outside_usa_are_rejected(places, geocoder, text):
    with pytest.raises(LocationOutsideUSA):
        geocoder.resolve(text)


def test_out_of_range_coordinates(geocoder):
    with pytest.raises(LocationNotFound, match="out of range"):
        geocoder.resolve("95.0, 10.0")


def test_canadian_region_is_rejected(places, geocoder):
    with pytest.raises(LocationOutsideUSA, match="Canada"):
        geocoder.resolve("Toronto, ON")


def test_empty_location(geocoder):
    with pytest.raises(LocationNotFound, match="empty"):
        geocoder.resolve("   ")


def test_fallback_geocoder_is_used_and_cached(places, geocoder, upstream):
    upstream.on(
        "nominatim.test",
        httpx.Response(200, json=[{"lat": "38.8977", "lon": "-77.0365", "display_name": "White House"}]),
    )
    with ExternalCallLog() as calls:
        first = geocoder.resolve("1600 Pennsylvania Ave NW, Washington, DC")
        second = geocoder.resolve("1600 pennsylvania ave nw, washington, dc")
    assert (first.label, first.source, first.latitude) == ("White House", "geocoder", 38.8977)
    assert second == first.__class__(second.query, "White House", 38.8977, -77.0365, "geocoder")
    assert calls.count("geocoding") == 1
    assert upstream.count("nominatim.test") == 1


def test_fallback_misses_are_cached_too(places, geocoder, upstream):
    upstream.on("nominatim.test", httpx.Response(200, json=[]))
    for _ in range(2):
        with pytest.raises(LocationNotFound, match="Could not find 'Atlantis' in the USA"):
            geocoder.resolve("Atlantis")
    assert upstream.count() == 1


def test_without_fallback_unknown_places_fail_fast(places, settings):
    settings.GEOCODER_FALLBACK_ENABLED = False
    geocoder = Geocoder.from_settings()
    assert geocoder.fallback is None
    with pytest.raises(LocationNotFound, match="City, ST"):
        geocoder.resolve("Atlantis, TX")


def test_from_settings_enables_fallback_by_default():
    assert isinstance(Geocoder.from_settings().fallback, NominatimClient)
