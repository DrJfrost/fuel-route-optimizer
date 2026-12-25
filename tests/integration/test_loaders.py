import gzip
import shutil
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command

from apps.common.models import DataImport
from apps.places.loader import load_places
from apps.places.models import Place
from apps.stations.index import get_station_index
from apps.stations.loader import load_fuel_stations
from apps.stations.models import FuelStation

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
PLACES_CSV = FIXTURES / "places_sample.csv"
FUEL_CSV = FIXTURES / "fuel_prices_sample.csv"

pytestmark = pytest.mark.django_db


# --- Places --------------------------------------------------------------------------------------
def test_load_places_computes_lookup_keys_and_skips_bad_rows():
    result = load_places(PLACES_CSV)
    assert (result.loaded, result.skipped_rows, result.unchanged) == (5, 2, False)
    stl = Place.objects.get(geoname_id=3)
    assert (stl.search_key, stl.compact_key) == ("saint louis", "saintlouis")
    alias = Place.objects.get(name="New York")
    assert alias.geoname_id is None
    assert alias.alias_of == "New York City"
    assert DataImport.objects.get(dataset="places").row_count == 5


def test_load_places_is_idempotent_unless_forced(tmp_path):
    gz = tmp_path / "places.csv.gz"
    with PLACES_CSV.open("rb") as src, gzip.open(gz, "wb") as dst:
        shutil.copyfileobj(src, dst)
    assert load_places(gz).unchanged is False
    first_ids = set(Place.objects.values_list("id", flat=True))
    assert load_places(gz).unchanged is True
    assert set(Place.objects.values_list("id", flat=True)) == first_ids
    assert load_places(gz, force=True).unchanged is False
    assert Place.objects.count() == 5


def test_load_places_rejects_missing_columns(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("name,region\nX,TX\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing columns"):
        load_places(bad)


def test_load_places_command(tmp_path):
    out = StringIO()
    call_command("load_places", file=PLACES_CSV, stdout=out)
    assert "Loaded 5 places (2 skipped)" in out.getvalue()
    out = StringIO()
    call_command("load_places", file=PLACES_CSV, stdout=out)
    assert "unchanged" in out.getvalue()
    with pytest.raises(SystemExit):
        call_command("load_places", file=tmp_path / "missing.csv", stderr=StringIO())


# --- Fuel stations -------------------------------------------------------------------------------
@pytest.fixture
def gazetteer():
    load_places(PLACES_CSV)


def test_load_fuel_stations_dedupes_cleans_and_geocodes(gazetteer):
    result = load_fuel_stations(FUEL_CSV)
    assert (result.rows_read, result.invalid_rows, result.stations) == (11, 3, 4)
    assert result.unmatched == ["Atlantis, ZZ", "Unknownville, TX"]

    alpha = FuelStation.objects.get(opis_id=1)
    assert alpha.retail_price == Decimal("3.25")  # lowest of the three posted prices
    assert alpha.price_samples == 3
    assert (alpha.name, alpha.address, alpha.city) == ("ALPHA STOP #1", "I-70, EXIT 1", "Westville")
    assert (alpha.latitude, alpha.longitude, alpha.geocoded_to) == (38.0, -100.0, "Westville, KS")

    assert FuelStation.objects.get(opis_id=2).geocoded_to == "McCalla, AL"  # "Mc Calla" spacing
    saint = FuelStation.objects.get(opis_id=3)
    assert (saint.geocoded_to, saint.rack_id) == ("St. Louis, MO", None)
    assert FuelStation.objects.get(opis_id=4).country == "CA"

    record = DataImport.objects.get(dataset="fuel_stations")
    assert record.stats["unique_stations"] == 6  # ids 1-6; rows 7, 8 and "x" are invalid
    assert record.stats["unmatched_cities"] == ["Atlantis, ZZ", "Unknownville, TX"]


def test_load_fuel_stations_is_idempotent_and_tracks_gazetteer_version(gazetteer, tmp_path):
    assert load_fuel_stations(FUEL_CSV).unchanged is False
    assert load_fuel_stations(FUEL_CSV).unchanged is True
    # A new gazetteer can change coordinates, so it must trigger a re-import.
    changed = tmp_path / "places.csv"
    changed.write_text(PLACES_CSV.read_text(encoding="utf-8") + "9,Unknownville,TX,US,31,-97,10,PPL,\n")
    load_places(changed)
    result = load_fuel_stations(FUEL_CSV)
    assert result.unchanged is False
    assert result.unmatched == ["Atlantis, ZZ"]


def test_import_refreshes_the_in_memory_station_index(gazetteer, django_capture_on_commit_callbacks):
    assert len(get_station_index()) == 0
    with django_capture_on_commit_callbacks(execute=True):
        load_fuel_stations(FUEL_CSV)
    assert len(get_station_index()) == 3  # the Toronto station is stored but not offered for US trips


def test_load_fuel_stations_rejects_wrong_header(gazetteer, tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("id,price\n1,3.0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing columns"):
        load_fuel_stations(bad)


def test_load_fuel_stations_command(gazetteer, tmp_path):
    out = StringIO()
    call_command("load_fuel_stations", file=FUEL_CSV, stdout=out)
    text = out.getvalue()
    assert "Imported 4 stations from 11 rows (3 invalid, 2 cities not geocoded)" in text
    assert "not geocoded: Atlantis, ZZ" in text
    out = StringIO()
    call_command("load_fuel_stations", file=FUEL_CSV, stdout=out)
    assert "unchanged" in out.getvalue()
    with pytest.raises(SystemExit):
        call_command("load_fuel_stations", file=tmp_path / "missing.csv", stderr=StringIO())


def test_load_fuel_stations_command_requires_gazetteer():
    err = StringIO()
    with pytest.raises(SystemExit):
        call_command("load_fuel_stations", file=FUEL_CSV, stderr=err)
    assert "load_places" in err.getvalue()


# --- The real shipped data -----------------------------------------------------------------------
def test_shipped_dataset_geocodes_every_station():
    """Regression guard for the committed data files: 100% of stations must be locatable."""
    load_places(settings.PLACES_CSV)
    result = load_fuel_stations(settings.FUEL_PRICES_CSV)
    assert result.rows_read == 8151
    assert result.invalid_rows == 0
    assert result.stations == 6738
    assert result.unmatched == []
