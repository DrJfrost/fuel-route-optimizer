"""Turn user input ("Chicago, IL", "41.88,-87.63", "1600 Pennsylvania Ave, Washington DC")
into a US coordinate, preferring the offline gazetteer so most requests need no external call.

Resolution order:
  1. ``lat,lon`` -> validated to be inside the USA
  2. ``City, ST`` / ``City, State`` / ``City ST`` / ``City`` -> ``Place`` table (no network)
  3. anything else -> Nominatim (cached), restricted to the USA
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Literal

from django.conf import settings
from django.core.cache import cache
from rest_framework import status

from apps.common.exceptions import ServiceError
from apps.places.models import Place
from apps.places.services.nominatim import NominatimClient, NominatimResult
from core.geo import LatLon, haversine_miles
from core.text import CA_PROVINCES, compact_key, place_key, region_code

_COORDINATES = re.compile(r"^\s*\(?\s*([-+]?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*([-+]?\d{1,3}(?:\.\d+)?)\s*\)?\s*$")
_COUNTRY_SUFFIX = re.compile(r"[,\s]+(?:u\.?s\.?a?\.?|united states(?: of america)?)\s*$", re.IGNORECASE)
_ZIP_SUFFIX = re.compile(r"\s+\d{5}(?:-\d{4})?\s*$")
_NEGATIVE_CACHE_TTL = 60 * 60

# Coarse bounding boxes: contiguous US, Alaska, Hawaii, Puerto Rico. Combined with the
# nearest-gazetteer-town check this rejects most points in Canada, the oceans, etc.
_US_BOXES = (
    (24.3, 49.5, -125.0, -66.8),
    (51.0, 71.6, -180.0, -129.9),
    (18.8, 22.4, -160.6, -154.7),
    (17.8, 18.6, -67.4, -65.1),
)


class LocationNotFound(ServiceError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    code = "location_not_found"


class LocationOutsideUSA(ServiceError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    code = "location_outside_usa"


Source = Literal["gazetteer", "coordinates", "geocoder"]


@dataclass(frozen=True, slots=True)
class ResolvedLocation:
    query: str
    label: str
    latitude: float
    longitude: float
    source: Source

    @property
    def point(self) -> LatLon:
        return LatLon(self.latitude, self.longitude)


def split_city_region(text: str) -> tuple[str, str | None]:
    """``"Austin, Texas 78701, USA"`` -> ``("Austin", "TX")``; region is ``None`` if absent."""
    cleaned = _ZIP_SUFFIX.sub("", _COUNTRY_SUFFIX.sub("", text.strip())).strip(" ,")
    if "," in cleaned:
        name, _, tail = cleaned.rpartition(",")
        code = region_code(tail)
        if code:
            return name.strip(" ,"), code
        return cleaned, None
    parts = cleaned.rsplit(" ", 1)
    if len(parts) == 2 and len(parts[1]) == 2 and (code := region_code(parts[1])):
        return parts[0].strip(), code
    return cleaned, None


def find_place(name: str, region: str | None) -> Place | None:
    """Best gazetteer match for a US place name (largest population wins on ties)."""
    queryset = Place.objects.filter(country="US")
    if region:
        queryset = queryset.filter(region=region)
    for field, key in (("search_key", place_key(name)), ("compact_key", compact_key(name))):
        if key:
            match = queryset.filter(**{field: key}).order_by("-population", "id").first()
            if match:
                return match
    return None


def in_us_bounding_boxes(point: LatLon) -> bool:
    return any(
        lat_lo <= point.lat <= lat_hi and lon_lo <= point.lon <= lon_hi for lat_lo, lat_hi, lon_lo, lon_hi in _US_BOXES
    )


def nearest_place(point: LatLon, *, search_degrees: float = 1.0) -> Place | None:
    nearby = list(
        Place.objects.filter(
            latitude__range=(point.lat - search_degrees, point.lat + search_degrees),
            longitude__range=(point.lon - search_degrees, point.lon + search_degrees),
            alias_of="",  # aliases duplicate real places' coordinates ("NYC" = New York City)
        ).only("name", "region", "country", "latitude", "longitude")
    )
    if not nearby:
        return None
    distances = haversine_miles(point.lat, point.lon, [p.latitude for p in nearby], [p.longitude for p in nearby])
    return nearby[int(distances.argmin())]


class Geocoder:
    def __init__(self, fallback: NominatimClient | None) -> None:
        self.fallback = fallback

    @classmethod
    def from_settings(cls) -> Geocoder:
        fallback = NominatimClient(settings.NOMINATIM_BASE_URL) if settings.GEOCODER_FALLBACK_ENABLED else None
        return cls(fallback)

    def resolve(self, query: str) -> ResolvedLocation:
        text = " ".join(query.split())
        if not text:
            msg = "Location must not be empty."
            raise LocationNotFound(msg)

        if match := _COORDINATES.match(text):
            return self._from_coordinates(text, float(match.group(1)), float(match.group(2)))

        name, region = split_city_region(text)
        if region in CA_PROVINCES:
            msg = f"'{query}' is in Canada; start and finish must be within the USA."
            raise LocationOutsideUSA(msg, details={"query": query})
        if place := find_place(name, region):
            return ResolvedLocation(text, place.label, place.latitude, place.longitude, "gazetteer")

        if self.fallback is None:
            msg = f"Could not find '{query}'. Try the form 'City, ST' (for example 'Dallas, TX')."
            raise LocationNotFound(msg, details={"query": query})
        return self._from_fallback(text, original=query)

    def _from_coordinates(self, text: str, lat: float, lon: float) -> ResolvedLocation:
        try:
            point = LatLon(lat, lon)
        except ValueError as exc:
            raise LocationNotFound(str(exc), details={"query": text}) from exc
        outside = LocationOutsideUSA(f"The coordinates {lat}, {lon} are not within the USA.", details={"query": text})
        if not in_us_bounding_boxes(point):
            raise outside
        nearest = nearest_place(point)
        if nearest is not None and nearest.country != "US":  # e.g. Toronto is inside the CONUS box
            raise outside
        label = f"{lat:.5f}, {lon:.5f}" + (f" (near {nearest.label})" if nearest else "")
        return ResolvedLocation(text, label, lat, lon, "coordinates")

    def _from_fallback(self, text: str, *, original: str) -> ResolvedLocation:
        assert self.fallback is not None  # noqa: S101 - narrowed by caller
        cache_key = "geocode:v1:" + hashlib.sha256(text.lower().encode()).hexdigest()
        cached = cache.get(cache_key)
        if cached is None:
            result = self.fallback.search(text)
            cached = {"lat": result.latitude, "lon": result.longitude, "label": result.display_name} if result else {}
            cache.set(cache_key, cached, settings.GEOCODE_CACHE_TTL_SECONDS if result else _NEGATIVE_CACHE_TTL)
        if not cached:
            msg = f"Could not find '{original}' in the USA."
            raise LocationNotFound(msg, details={"query": original})
        result = NominatimResult(cached["lat"], cached["lon"], cached["label"])
        return ResolvedLocation(text, result.display_name, result.latitude, result.longitude, "geocoder")
