"""Place-name normalisation shared by the gazetteer loader, station geocoding and user input.

The fuel price file and GeoNames spell the same town differently ("Mc Calla" / "McCalla",
"Sault Ste Marie" / "Sault Ste. Marie", "S Coffeyville" / "South Coffeyville", "Bronx" /
"The Bronx"). Two keys make those collide:

* :func:`place_key` - folded, punctuation-free, abbreviations expanded ("saint louis")
* :func:`compact_key` - the same without spaces ("saintlouis"), for spacing variants
"""

from __future__ import annotations

import re
import unicodedata

_TOKEN_EXPANSIONS = {"st": "saint", "ste": "sainte", "mt": "mount", "ft": "fort", "pt": "point"}
_LEADING_DIRECTIONS = {"n": "north", "s": "south", "e": "east", "w": "west"}
_DROPPED_CHARS = re.compile(r"['’`.]")  # noqa: RUF001 - curly apostrophe is intentional
_PARENTHESES = re.compile(r"\(.*?\)")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")

US_STATES: dict[str, str] = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}  # fmt: skip

CA_PROVINCES: dict[str, str] = {
    "AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "NT": "Northwest Territories",
    "NU": "Nunavut", "ON": "Ontario", "PE": "Prince Edward Island", "QC": "Quebec",
    "SK": "Saskatchewan", "YT": "Yukon",
}  # fmt: skip

_REGION_BY_NAME = {
    **{place_name.lower(): code for code, place_name in US_STATES.items()},
    **{place_name.lower(): code for code, place_name in CA_PROVINCES.items()},
    "washington dc": "DC",
    "washington d c": "DC",
}


def fold(text: str) -> str:
    """Lower-case ASCII with accents removed (``"Saint-Jérôme"`` -> ``"saint-jerome"``)."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower().strip()


def place_key(name: str) -> str:
    """Canonical lookup key for a place name."""
    text = _PARENTHESES.sub(" ", _DROPPED_CHARS.sub("", fold(name)))
    tokens = _NON_ALNUM.sub(" ", text).split()
    if not tokens:
        return ""
    if tokens[0] == "the" and len(tokens) > 1:
        tokens = tokens[1:]
    if tokens[0] in _LEADING_DIRECTIONS and len(tokens) > 1:
        tokens[0] = _LEADING_DIRECTIONS[tokens[0]]
    return " ".join(_TOKEN_EXPANSIONS.get(token, token) for token in tokens)


def compact_key(name: str) -> str:
    """:func:`place_key` without spaces, so "Mc Calla" and "McCalla" match."""
    return place_key(name).replace(" ", "")


def region_code(text: str) -> str | None:
    """Map ``"tx"``, ``"Texas"`` or ``"T.X."`` to ``"TX"``; ``None`` if not a US state/CA province."""
    cleaned = _NON_ALNUM.sub(" ", _DROPPED_CHARS.sub("", fold(text))).strip()
    if not cleaned:
        return None
    candidate = cleaned.replace(" ", "").upper()
    if len(candidate) == 2 and (candidate in US_STATES or candidate in CA_PROVINCES):
        return candidate
    return _REGION_BY_NAME.get(cleaned)


def country_of_region(code: str) -> str | None:
    if code in US_STATES:
        return "US"
    if code in CA_PROVINCES:
        return "CA"
    return None
