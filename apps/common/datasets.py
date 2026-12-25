"""Helpers for idempotent reference-data loads (see :class:`apps.common.models.DataImport`)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from apps.common.models import DataImport


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def is_current(dataset: str, sha256: str) -> bool:
    return DataImport.objects.filter(dataset=dataset, sha256=sha256).exists()


def record_import(dataset: str, *, source: Path, sha256: str, row_count: int, stats: dict[str, Any]) -> DataImport:
    record, _ = DataImport.objects.update_or_create(
        dataset=dataset,
        defaults={"source": str(source), "sha256": sha256, "row_count": row_count, "stats": stats},
    )
    return record
