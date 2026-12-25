from django.db import models


class FuelStation(models.Model):
    """A truck stop from the OPIS fuel price file, geocoded to its city.

    The source file lists some stations several times with different prices; the loader keeps
    one row per OPIS id with the lowest posted price (``price_samples`` = rows seen).
    """

    opis_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=120)
    region = models.CharField(max_length=2, help_text="US state or Canadian province code")
    country = models.CharField(max_length=2)
    rack_id = models.PositiveIntegerField(null=True, blank=True)
    retail_price = models.DecimalField(max_digits=10, decimal_places=8, help_text="USD per gallon")
    price_samples = models.PositiveSmallIntegerField(default=1)
    latitude = models.FloatField()
    longitude = models.FloatField()
    geocoded_to = models.CharField(max_length=200, help_text="Gazetteer place the station was located at")

    class Meta:
        indexes = [models.Index(fields=["region", "retail_price"], name="station_region_price_idx")]
        ordering = ["region", "city", "name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.region})"
