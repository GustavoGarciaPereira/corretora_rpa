from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BulkStatusResult:
    updated: int
    unchanged: int
    missing: int
