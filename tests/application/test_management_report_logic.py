from __future__ import annotations

from datetime import date

from corretor.application.dto import PendencyView
from corretor.application.logic import (
    SEM_PRODUTOR,
    aging_bucket_key,
    build_management_report,
)
from corretor.domain.enums import PendencyKind, WorkflowStatus


def _view(
    *,
    due: date,
    amount: int,
    producer: str = "Ana",
    insurer_slug: str = "alpha",
    insurer_name: str = "Seguradora Alpha",
    status: WorkflowStatus = WorkflowStatus.DETECTADA,
) -> PendencyView:
    today = date(2026, 12, 20)
    return PendencyView(
        id=1,
        insurer_id=1,
        insurer_name=insurer_name,
        insurer_slug=insurer_slug,
        kind=PendencyKind.PARCELA,
        policy_id=1,
        insured_name="Cliente Fictício",
        policy_number="P-1",
        branch="Auto",
        installment_number=1,
        due_date=due,
        amount_cents=amount,
        boleto_url="",
        boleto_code="",
        external_id="",
        alerts="",
        payment_method="",
        adjusted_vigency="",
        insurer_status="",
        workflow_status=status,
        action="",
        action_date=None,
        new_due_date=None,
        deadline=None,
        assigned_to="",
        producer=producer,
        today=today,
    )


def test_aging_buckets_e_totais_do_relatorio() -> None:
    today = date(2026, 12, 20)
    items = [
        _view(due=date(2026, 12, 25), amount=10_000),
        _view(due=date(2026, 12, 20), amount=20_000),
        _view(due=date(2026, 12, 15), amount=30_000, status=WorkflowStatus.VENCIDA),
        _view(
            due=date(2026, 11, 25),
            amount=40_000,
            producer="",
            insurer_slug="beta",
            insurer_name="Seguradora Beta",
        ),
        _view(due=date(2026, 10, 15), amount=50_000, producer="Ana"),
    ]

    report = build_management_report(items, today)

    assert report.total_count == 5
    assert report.total_cents == 150_000
    assert report.overdue_count == 3
    assert report.overdue_cents == 120_000
    assert [(bucket.key, bucket.count, bucket.amount_cents) for bucket in report.buckets] == [
        ("a_vencer", 1, 10_000),
        ("vence_hoje", 1, 20_000),
        ("1_7", 1, 30_000),
        ("8_30", 1, 40_000),
        ("31_60", 0, 0),
        ("60_mais", 1, 50_000),
    ]
    assert [(row.key, row.total_count, row.overdue_count) for row in report.by_insurer] == [
        ("alpha", 4, 2),
        ("beta", 1, 1),
    ]
    alpha = report.by_insurer[0]
    assert alpha.overdue_cents == 80_000
    assert alpha.worst_overdue_days == 66
    assert [(row.key, row.label, row.total_count) for row in report.by_producer] == [
        ("Ana", "Ana", 4),
        (SEM_PRODUTOR, "Sem produtor", 1),
    ]
    assert aging_bucket_key(items[0]) == "a_vencer"
    assert aging_bucket_key(items[2]) == "1_7"


def test_relatorio_vazio() -> None:
    report = build_management_report([], date(2026, 12, 20))

    assert report.total_count == 0
    assert report.total_cents == 0
    assert report.overdue_count == 0
    assert all(bucket.count == 0 for bucket in report.buckets)
    assert report.by_insurer == ()
    assert report.by_producer == ()
