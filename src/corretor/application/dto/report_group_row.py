from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReportGroupRow:
    key: str
    label: str
    total_count: int
    overdue_count: int
    total_cents: int
    overdue_cents: int
    worst_overdue_days: int
