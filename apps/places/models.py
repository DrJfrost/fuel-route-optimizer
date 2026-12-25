from django.db import models


class Place(models.Model):
    """A populated place from GeoNames (US + Canada), used for offline geocoding.

    ``search_key``/``compact_key`` are produced by :mod:`core.text` so lookups tolerate the
    spelling variants found in the fuel price file and in user input.
    """

    geoname_id = models.PositiveBigIntegerField(null=True, blank=True, help_text="Empty for curated aliases")
    name = models.CharField(max_length=200)
    search_key = models.CharField(max_length=200)
    compact_key = models.CharField(max_length=200)
    region = models.CharField(max_length=2, help_text="US state or Canadian province code")
    country = models.CharField(max_length=2)
    latitude = models.FloatField()
    longitude = models.FloatField()
    population = models.PositiveBigIntegerField(default=0)
    feature_code = models.CharField(max_length=10, blank=True)
    alias_of = models.CharField(max_length=200, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["search_key", "region"], name="place_search_region_idx"),
            models.Index(fields=["compact_key", "region"], name="place_compact_region_idx"),
            models.Index(fields=["latitude", "longitude"], name="place_lat_lon_idx"),
        ]
        ordering = ["-population", "name"]

    def __str__(self) -> str:
        return self.label

    @property
    def label(self) -> str:
        return f"{self.name}, {self.region}"
