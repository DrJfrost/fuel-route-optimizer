from django.contrib import admin

from apps.stations.models import FuelStation


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = ("name", "city", "region", "retail_price", "price_samples", "geocoded_to")
    list_filter = ("country", "region")
    search_fields = ("name", "city", "address", "opis_id")
    ordering = ("retail_price",)
    readonly_fields = [field.name for field in FuelStation._meta.fields]
