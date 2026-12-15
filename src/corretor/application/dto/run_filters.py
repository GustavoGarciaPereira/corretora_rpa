from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class RunFilters:
    insurer_slug: str = ""
    status: str = ""
    started_after: datetime | None = None


__all__ = ["RunFilters"]
