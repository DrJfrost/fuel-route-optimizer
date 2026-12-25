import pytest

from core.text import compact_key, country_of_region, fold, place_key, region_code


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("St. Louis", "saint louis"),
        ("Saint Louis", "saint louis"),
        ("Sault Ste. Marie", "sault sainte marie"),
        ("Port St Lucie", "port saint lucie"),
        ("Mt. Vernon", "mount vernon"),
        ("Ft Worth", "fort worth"),
        ("S Coffeyville", "south coffeyville"),
        ("N Little Rock", "north little rock"),
        ("The Bronx", "bronx"),
        ("O'Neill", "oneill"),
        ("Effingham                               ", "effingham"),
        ("Coeur d’Alene", "coeur dalene"),  # noqa: RUF001 - curly apostrophe on purpose
        ("Saint-Jérôme", "saint jerome"),
        ("Winston-Salem", "winston salem"),
        ("Fort Wayne (Allen County)", "fort wayne"),
        ("S", "s"),  # a lone direction letter is a name, not a prefix
        ("The", "the"),
        ("...", ""),
    ],
)
def test_place_key(raw, expected):
    assert place_key(raw) == expected


def test_compact_key_ignores_spacing():
    assert compact_key("Mc Calla") == compact_key("McCalla") == "mccalla"
    assert compact_key("De Forest") == compact_key("DeForest")


def test_fold_removes_accents_and_case():
    assert fold("  Montréal ") == "montreal"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("TX", "TX"),
        ("tx", "TX"),
        ("Texas", "TX"),
        ("new york", "NY"),
        ("D.C.", "DC"),
        ("Washington DC", "DC"),
        ("Ontario", "ON"),
        ("ZZ", None),
        ("", None),
        ("Atlantis", None),
    ],
)
def test_region_code(raw, expected):
    assert region_code(raw) == expected


def test_country_of_region():
    assert country_of_region("TX") == "US"
    assert country_of_region("ON") == "CA"
    assert country_of_region("ZZ") is None
