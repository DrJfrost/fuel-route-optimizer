from django.contrib import admin

from apps.common.models import DataImport


@admin.register(DataImport)
class DataImportAdmin(admin.ModelAdmin):
    list_display = ("dataset", "row_count", "sha256", "imported_at")
    readonly_fields = ("dataset", "source", "sha256", "row_count", "stats", "imported_at")
