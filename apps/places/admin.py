from django.contrib import admin

from apps.places.models import Place


@admin.register(Place)
class PlaceAdmin(admin.ModelAdmin):
    list_display = ("name", "region", "country", "population", "feature_code", "alias_of")
    list_filter = ("country", "region")
    search_fields = ("name", "search_key")
    readonly_fields = [field.name for field in Place._meta.fields]
