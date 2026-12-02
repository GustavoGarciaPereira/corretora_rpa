from __future__ import annotations

from datetime import date

import pytest

from corretor.application.dto import PendencyFilters
from corretor.application.ports import AdapterProvider
from corretor.application.services import CollectionService
from corretor.domain.entities import AdapterFetchResult, AdapterManifest, RawInstallment
from corretor.domain.enums import InsurerState, PendencyKind, RunStatus, WorkflowStatus
from corretor.domain.errors import AdapterError, AdapterSessionExpired
from corretor.domain.ports import InsurerAdapter


def raw(number: int, kind: PendencyKind) -> RawInstallment:
    return RawInstallment(
        policy_number=f"{kind.value}-{number}",
        insured_name="Cliente Fictício",
        branch="Auto",
        installment_number=number,
        due_date=date(2026, 11, 10),
        amount_cents=10_000,
        producer="Beto",
        kind=kind,
    )


class StaticReportAdapter:
    def __init__(
        self,
        items: list[RawInstallment],
        completed_kinds: set[PendencyKind],
        errors: tuple[str, ...] = (),
        fail_with: Exception | None = None,
    ) -> None:
        self.manifest = AdapterManifest(slug="demo", name="Demo", version="0.1.0")
        self.items = items
        self.completed_kinds = completed_kinds
        self.errors = errors
        self.fail_with = fail_with

    def fetch_pending(self) -> list[RawInstallment]:
        return list(self.items)

    def fetch_pending_report(self) -> AdapterFetchResult:
        if self.fail_with is not None:
            raise self.fail_with
        return AdapterFetchResult(
            items=tuple(self.items),
            completed_kinds=frozenset(self.completed_kinds),
            errors=self.errors,
        )


class StubProvider(AdapterProvider):
    def __init__(self, adapter: InsurerAdapter) -> None:
        self.adapter = adapter

    def get(self, slug: str) -> InsurerAdapter:
        return self.adapter

    def has(self, slug: str) -> bool:
        return slug == "demo"

    def manifests(self):
        return [self.adapter.manifest]


def service_for(container, store, adapter: StaticReportAdapter) -> CollectionService:
    return CollectionService(
        store=store,
        provider=StubProvider(adapter),
        evidence=container.evidence,
        clock=container.clock,
    )


def statuses_by_kind(store, container) -> dict[PendencyKind, WorkflowStatus]:
    views = store.list_pendencies(PendencyFilters(), container.clock.today())
    return {view.kind: view.workflow_status for view in views}


def test_fetch_result_exige_tipo_concluido() -> None:
    with pytest.raises(ValueError, match="completed_kinds"):
        AdapterFetchResult(items=(), completed_kinds=frozenset())


def test_fetch_result_rejeita_item_de_tipo_nao_concluido() -> None:
    with pytest.raises(ValueError, match="não concluídos"):
        AdapterFetchResult(
            items=(raw(1, PendencyKind.PARCELA),),
            completed_kinds=frozenset({PendencyKind.PROPOSTA}),
        )


def test_partial_nao_regulariza_parcela_nao_verificada(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    parcela = raw(1, PendencyKind.PARCELA)
    proposta = raw(1, PendencyKind.PROPOSTA)
    adapter = StaticReportAdapter(
        [parcela, proposta],
        {PendencyKind.PARCELA, PendencyKind.PROPOSTA},
    )
    service = service_for(container, store, adapter)

    assert service.collect("demo").status is RunStatus.SUCCESS

    adapter.items = [proposta]
    adapter.completed_kinds = {PendencyKind.PROPOSTA}
    adapter.errors = ("parcelas em atraso: timeout",)
    outcome = service.collect("demo")

    assert outcome.status is RunStatus.PARTIAL
    assert "parcelas em atraso" in outcome.error
    assert statuses_by_kind(store, container)[PendencyKind.PARCELA] is WorkflowStatus.DETECTADA
    assert store.list_runs(1)[0].status is RunStatus.PARTIAL


def test_partial_nao_regulariza_proposta_nao_verificada(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    parcela = raw(1, PendencyKind.PARCELA)
    proposta = raw(1, PendencyKind.PROPOSTA)
    adapter = StaticReportAdapter(
        [parcela, proposta],
        {PendencyKind.PARCELA, PendencyKind.PROPOSTA},
    )
    service = service_for(container, store, adapter)

    assert service.collect("demo").status is RunStatus.SUCCESS

    adapter.items = [parcela]
    adapter.completed_kinds = {PendencyKind.PARCELA}
    adapter.errors = ("propostas pendentes: layout mudou",)
    outcome = service.collect("demo")

    assert outcome.status is RunStatus.PARTIAL
    assert statuses_by_kind(store, container)[PendencyKind.PROPOSTA] is WorkflowStatus.DETECTADA


def test_fonte_desligada_nao_regulariza_o_tipo(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    parcela = raw(1, PendencyKind.PARCELA)
    proposta = raw(1, PendencyKind.PROPOSTA)
    adapter = StaticReportAdapter(
        [parcela, proposta],
        {PendencyKind.PARCELA, PendencyKind.PROPOSTA},
    )
    service = service_for(container, store, adapter)

    assert service.collect("demo").status is RunStatus.SUCCESS

    adapter.items = [parcela]
    adapter.completed_kinds = {PendencyKind.PARCELA}
    outcome = service.collect("demo")

    assert outcome.status is RunStatus.SUCCESS
    assert statuses_by_kind(store, container)[PendencyKind.PROPOSTA] is WorkflowStatus.DETECTADA


def test_todas_as_fontes_falham_geram_failed(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    adapter = StaticReportAdapter(
        [],
        {PendencyKind.PARCELA},
        fail_with=AdapterError("portal indisponível"),
    )
    service = service_for(container, store, adapter)

    outcome = service.collect("demo")

    assert outcome.status is RunStatus.FAILED
    assert "portal indisponível" in outcome.error
    assert store.list_runs(1)[0].status is RunStatus.FAILED


def test_sessao_expirada_preserva_ultimo_sucesso(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    parcela = raw(1, PendencyKind.PARCELA)
    adapter = StaticReportAdapter([parcela], {PendencyKind.PARCELA})
    service = service_for(container, store, adapter)

    assert service.collect("demo").status is RunStatus.SUCCESS

    adapter.fail_with = AdapterSessionExpired("sessão expirada")
    outcome = service.collect("demo")

    assert outcome.status is RunStatus.NEEDS_ATTENTION
    health = store.list_insurer_health(container.stale_before())[0]
    assert health.last_success_at is not None
    assert health.state is InsurerState.NEEDS_ATTENTION
    assert statuses_by_kind(store, container)[PendencyKind.PARCELA] is WorkflowStatus.DETECTADA
