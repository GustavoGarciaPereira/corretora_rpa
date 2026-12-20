from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .aging_bucket import AgingBucket
from .report_group_row import ReportGroupRow


@dataclass(frozen=True, slots=True)
class ManagementReport:
    today: date
    total_count: int
    total_cents: int
    overdue_count: int
    overdue_cents: int
    buckets: tuple[AgingBucket, ...]
    by_insurer: tuple[ReportGroupRow, ...]
    by_producer: tuple[ReportGroupRow, ...]
