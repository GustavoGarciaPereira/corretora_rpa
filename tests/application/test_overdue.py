from __future__ import annotations

from datetime import date, timedelta

from corretor.application.dto import PendencyFilters
from corretor.application.ports import AdapterProvider
from corretor.application.services import CollectionService
from corretor.domain.entities import AdapterManifest, RawInstallment
from corretor.domain.enums import RunStatus, WorkflowStatus
from corretor.domain.ports import InsurerAdapter


class StaticAdapter:
    def __init__(self, items: list[RawInstallment]) -> None:
        self.manifest = AdapterManifest(slug="demo", name="Demo", version="0.1.0")
        self.items = items

    def fetch_pending(self) -> list[RawInstallment]:
        return list(self.items)


class StubProvider(AdapterProvider):
    def __init__(self, adapter: InsurerAdapter) -> None:
        self.adapter = adapter

    def get(self, slug: str) -> InsurerAdapter:
        return self.adapter

    def has(self, slug: str) -> bool:
        return slug == "demo"

    def manifests(self):
        return [self.adapter.manifest]


def raw(number: int, due: date) -> RawInstallment:
    return RawInstallment(
        policy_number="0001",
        insured_name="Cliente Fictício",
        branch="Auto",
        installment_number=number,
        due_date=due,
        amount_cents=10_000,
        producer="Beto",
    )


def test_mark_overdue_marca_apenas_vencidas_e_e_idempotente(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    today = container.clock.today()
    adapter = StaticAdapter(
        [
            raw(1, today - timedelta(days=1)),
            raw(2, today + timedelta(days=1)),
        ]
    )
    service = CollectionService(
        store=store,
        provider=StubProvider(adapter),
        evidence=container.evidence,
        clock=container.clock,
    )
    assert service.collect("demo").status is RunStatus.SUCCESS

    assert container.pendency_service(store).mark_overdue() == 1

    views = store.list_pendencies(PendencyFilters(), today)
    statuses = {view.installment_number: view.workflow_status for view in views}
    assert statuses[1] is WorkflowStatus.VENCIDA
    assert statuses[2] is WorkflowStatus.DETECTADA

    overdue = next(view for view in views if view.workflow_status is WorkflowStatus.VENCIDA)
    detail = store.get_pendency_detail(overdue.id, today)
    assert detail is not None
    overdue_event = next(
        event for event in detail.events if event.note == "Vencimento ultrapassado"
    )
    assert overdue_event.actor == "sistema"
    assert [(c.field, c.before, c.after) for c in overdue_event.changes] == [
        ("workflow_status", "DETECTADA", "VENCIDA")
    ]

    assert container.pendency_service(store).mark_overdue() == 0

    overdue_filtered = store.list_pendencies(PendencyFilters(status="VENCIDAS"), today)
    assert [view.installment_number for view in overdue_filtered] == [1]
    summary = store.summary(today, container.stale_before())
    assert summary.overdue == 1
    assert summary.total_open == 1

    assert container.pendency_service(store).mark_overdue() == 0
