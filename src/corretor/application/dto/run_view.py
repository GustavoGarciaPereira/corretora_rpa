from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from corretor.domain.enums import RunOrigin, RunStatus


@dataclass(frozen=True, slots=True)
class RunView:
    id: int
    insurer_name: str
    status: RunStatus
    started_at: datetime
    finished_at: datetime | None
    items_found: int
    new_count: int
    resolved_count: int
    error: str
    evidence_path: str
    origin: str = ""

    @property
    def origin_label(self) -> str:
        try:
            return RunOrigin(self.origin).label
        except ValueError:
            return self.origin or "—"

    @property
    def duration_label(self) -> str:
        if self.finished_at is None:
            return "—"
        seconds = max(0, int((self.finished_at - self.started_at).total_seconds()))
        if seconds < 60:
            return f"{seconds}s"
        minutes, seconds = divmod(seconds, 60)
        if minutes < 60:
            return f"{minutes}min {seconds}s" if seconds else f"{minutes}min"
        hours, minutes = divmod(minutes, 60)
        return f"{hours}h {minutes}min" if minutes else f"{hours}h"
