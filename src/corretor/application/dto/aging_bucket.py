from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AgingBucket:
    key: str
    label: str
    count: int
    amount_cents: int
