from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date

from corretor.application.dto import AgingBucket, ManagementReport, ReportGroupRow
from corretor.application.dto.pendency_view import PendencyView

SEM_PRODUTOR = "__sem__"
SEM_PRODUTOR_LABEL = "Sem produtor"

BUCKET_DEFINITIONS: tuple[tuple[str, str], ...] = (
    ("a_vencer", "A vencer"),
    ("vence_hoje", "Vence hoje"),
    ("1_7", "1 a 7 dias"),
    ("8_30", "8 a 30 dias"),
    ("31_60", "31 a 60 dias"),
    ("60_mais", "Acima de 60 dias"),
)


def aging_bucket_key(item: PendencyView) -> str:
    days = item.days_until_due
    if days > 0:
        return "a_vencer"
    if days == 0:
        return "vence_hoje"
    overdue = -days
    if overdue <= 7:
        return "1_7"
    if overdue <= 30:
        return "8_30"
    if overdue <= 60:
        return "31_60"
    return "60_mais"


def aging_bucket_label(item: PendencyView) -> str:
    key = aging_bucket_key(item)
    return dict(BUCKET_DEFINITIONS)[key]


def _group_rows(
    items: Sequence[PendencyView],
    key_func: Callable[[PendencyView], tuple[str, str]],
) -> tuple[ReportGroupRow, ...]:
    groups: dict[str, dict] = {}
    for item in items:
        key, label = key_func(item)
        row = groups.setdefault(
            key,
            {
                "key": key,
                "label": label,
                "total_count": 0,
                "overdue_count": 0,
                "total_cents": 0,
                "overdue_cents": 0,
                "worst_overdue_days": 0,
            },
        )
        overdue = item.is_overdue
        row["total_count"] += 1
        row["total_cents"] += item.amount_cents
        if overdue:
            row["overdue_count"] += 1
            row["overdue_cents"] += item.amount_cents
            row["worst_overdue_days"] = max(row["worst_overdue_days"], item.days_overdue)
    rows = [ReportGroupRow(**data) for data in groups.values()]
    rows.sort(key=lambda row: (-row.overdue_cents, -row.total_cents, row.label))
    return tuple(rows)


def build_management_report(
    items: Sequence[PendencyView],
    today: date,
) -> ManagementReport:
    """Agrega pendências da fila de ação em aging, seguradora e produtor."""
    bucket_totals = {key: [0, 0] for key, _label in BUCKET_DEFINITIONS}
    total_cents = 0
    overdue_count = 0
    overdue_cents = 0
    for item in items:
        key = aging_bucket_key(item)
        bucket_totals[key][0] += 1
        bucket_totals[key][1] += item.amount_cents
        total_cents += item.amount_cents
        if item.is_overdue:
            overdue_count += 1
            overdue_cents += item.amount_cents
    buckets = tuple(
        AgingBucket(
            key=key, label=label, count=bucket_totals[key][0], amount_cents=bucket_totals[key][1]
        )
        for key, label in BUCKET_DEFINITIONS
    )
    by_insurer = _group_rows(items, lambda item: (item.insurer_slug, item.insurer_name))
    by_producer = _group_rows(
        items,
        lambda item: (
            item.producer.strip() or SEM_PRODUTOR,
            item.producer.strip() or SEM_PRODUTOR_LABEL,
        ),
    )
    return ManagementReport(
        today=today,
        total_count=len(items),
        total_cents=total_cents,
        overdue_count=overdue_count,
        overdue_cents=overdue_cents,
        buckets=buckets,
        by_insurer=by_insurer,
        by_producer=by_producer,
    )
