from django.db import models


class DataImport(models.Model):
    """Ledger of reference-data loads, so loaders can skip files that have not changed."""

    dataset = models.CharField(max_length=50, unique=True)
    source = models.CharField(max_length=500)
    sha256 = models.CharField(max_length=64)
    row_count = models.PositiveIntegerField(default=0)
    stats = models.JSONField(default=dict, blank=True)
    imported_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["dataset"]

    def __str__(self) -> str:
        return f"{self.dataset} ({self.row_count} rows, {self.sha256[:12]})"
