from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

import pytest

from corretor.application.dto import PendencyFilters
from corretor.application.ports import AdapterProvider
from corretor.application.services import CollectionService
from corretor.application.services.collection_lock_registry import DEFAULT_COLLECTION_LOCKS
from corretor.domain.entities import AdapterManifest, RawInstallment
from corretor.domain.enums import InsurerState, RunStatus, WorkflowStatus
from corretor.domain.errors import AdapterError, CollectionInProgressError
from corretor.domain.ports import InsurerAdapter


def raw(number: int, policy: str = "0001", due: date = date(2026, 11, 10)) -> RawInstallment:
    return RawInstallment(
        policy_number=policy,
        insured_name="Cliente Fictício",
        branch="Auto",
        installment_number=number,
        due_date=due,
        amount_cents=10_000,
        producer="Beto",
    )


class StaticAdapter:
    def __init__(self, items: list[RawInstallment], fail: bool = False) -> None:
        self.manifest = AdapterManifest(slug="demo", name="Demo", version="0.1.0")
        self.items = items
        self.fail = fail

    def fetch_pending(self) -> list[RawInstallment]:
        if self.fail:
            raise AdapterError("portal indisponível")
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


def service_for(container, store, adapter: StaticAdapter) -> CollectionService:
    return CollectionService(
        store=store,
        provider=StubProvider(adapter),
        evidence=container.evidence,
        clock=container.clock,
    )


def test_coleta_e_idempotente_e_regulariza_ausente(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    adapter = StaticAdapter([raw(1), raw(2)])
    service = service_for(container, store, adapter)
    today = container.clock.today()

    first = service.collect("demo")
    assert first.status is RunStatus.SUCCESS
    assert first.new_count == 2
    assert len(store.list_pendencies(PendencyFilters(), today)) == 2

    second = service.collect("demo")
    assert second.new_count == 0
    assert len(store.list_pendencies(PendencyFilters(), today)) == 2

    adapter.items = [raw(1)]
    third = service.collect("demo")
    assert third.resolved_count == 1
    views = store.list_pendencies(PendencyFilters(), today)
    statuses = {view.installment_number: view.workflow_status for view in views}
    assert statuses[1] is WorkflowStatus.DETECTADA
    assert statuses[2] is WorkflowStatus.REGULARIZADA


def test_falha_nao_apaga_dados_e_registra_run(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    adapter = StaticAdapter([raw(1)])
    service = service_for(container, store, adapter)
    today = container.clock.today()

    assert service.collect("demo").status is RunStatus.SUCCESS
    adapter.fail = True
    outcome = service.collect("demo")

    assert outcome.status is RunStatus.FAILED
    assert "portal indisponível" in outcome.error
    runs = store.list_runs(1)
    assert runs[0].status is RunStatus.FAILED
    assert runs[0].evidence_path
    views = store.list_pendencies(PendencyFilters(), today)
    assert len(views) == 1
    assert views[0].workflow_status is WorkflowStatus.DETECTADA
    health = store.list_insurer_health(container.stale_before())
    assert health[0].state is InsurerState.FAILED


def test_collect_all_com_plugin_demo_real(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    outcomes = container.collection_service(store).collect_all()
    assert len(outcomes) == 1
    assert outcomes[0].ok
    assert outcomes[0].items_found == 5


class MultiProvider(AdapterProvider):
    def __init__(self, adapters: list[InsurerAdapter]) -> None:
        self.adapters = {adapter.manifest.slug: adapter for adapter in adapters}

    def get(self, slug: str) -> InsurerAdapter:
        return self.adapters[slug]

    def has(self, slug: str) -> bool:
        return slug in self.adapters

    def manifests(self):
        return [adapter.manifest for adapter in self.adapters.values()]


def test_collect_all_coleta_somente_plugins_ready(container, store) -> None:
    adapters = []
    for slug, status in (
        ("ready", "ready"),
        ("discovery", "discovery"),
        ("disabled", "disabled"),
    ):
        adapter = StaticAdapter([])
        adapter.manifest = AdapterManifest(
            slug=slug,
            name=slug.title(),
            version="0.1.0",
            status=status,
        )
        adapters.append(adapter)
        store.create_insurer(slug, slug.title(), slug)

    service = CollectionService(
        store=store,
        provider=MultiProvider(adapters),
        evidence=container.evidence,
        clock=container.clock,
    )

    outcomes = service.collect_all()

    assert [outcome.insurer_slug for outcome in outcomes] == ["ready"]


def test_collect_all_ignora_plugin_discovery(container, store) -> None:
    ready = StaticAdapter([])
    discovery = StaticAdapter([])
    discovery.manifest = AdapterManifest(
        slug="bradesco",
        name="Bradesco Seguros",
        version="0.1.0",
        status="discovery",
    )
    store.create_insurer("demo", "Seguradora Demo", "demo")
    store.create_insurer("bradesco", "Bradesco Seguros", "bradesco")
    service = CollectionService(
        store=store,
        provider=MultiProvider([ready, discovery]),
        evidence=container.evidence,
        clock=container.clock,
    )

    outcomes = service.collect_all()

    assert [outcome.insurer_slug for outcome in outcomes] == ["demo"]


def test_coleta_manual_de_discovery_e_permitida_com_aviso(container, caplog, monkeypatch) -> None:
    caplog.set_level(
        "WARNING",
        logger="corretor.application.services.collection_service",
    )
    manifests = [
        replace(manifest, status="discovery") if manifest.slug == "bradesco" else manifest
        for manifest in container.plugins.manifests()
    ]
    monkeypatch.setattr(container.plugins, "manifests", lambda: manifests)

    outcome = container.collect("bradesco", auto_renew=False)

    assert outcome.status is RunStatus.NEEDS_ATTENTION
    assert "coleta manual de plugin em descoberta: bradesco" in caplog.text


def test_plugin_disabled_e_bloqueado_na_coleta_explicita(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    adapter = StaticAdapter([])
    adapter.manifest = AdapterManifest(
        slug="demo",
        name="Demo",
        version="0.1.0",
        status="disabled",
    )
    service = service_for(container, store, adapter)

    outcome = service.collect("demo")

    assert outcome.status is RunStatus.FAILED
    assert "desativado" in outcome.error


class EvidenceErrorAdapter:
    manifest = AdapterManifest(slug="demo", name="Demo", version="0.1.0")

    def fetch_pending(self) -> list[RawInstallment]:
        raise AdapterError(
            "API respondeu HTTP 500",
            evidence={"response_body": "CPF 12345678901; detalhe interno"},
        )


def test_busca_textual_escapa_wildcards(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    adapter = StaticAdapter(
        [
            raw(1, policy="100%"),
            raw(2, policy="100X"),
            raw(3, policy="A_B"),
            raw(4, policy="AXB"),
        ]
    )
    service_for(container, store, adapter).collect("demo")
    today = container.clock.today()

    percent = store.list_pendencies(PendencyFilters(q="100%"), today)
    assert [view.policy_number for view in percent] == ["100%"]

    underscore = store.list_pendencies(PendencyFilters(q="A_B"), today)
    assert [view.policy_number for view in underscore] == ["A_B"]


def test_coleta_simultanea_do_mesmo_slug_e_bloqueada(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    service = service_for(container, store, StaticAdapter([raw(1)]))

    with DEFAULT_COLLECTION_LOCKS.hold("demo") as acquired:
        assert acquired is True
        with pytest.raises(CollectionInProgressError):
            service.collect("demo")


def test_collect_all_ignora_slug_com_coleta_em_andamento(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    service = service_for(container, store, StaticAdapter([raw(1)]))

    with DEFAULT_COLLECTION_LOCKS.hold("demo") as acquired:
        assert acquired is True
        assert service.collect_all() == []


def test_detalhe_sensivel_da_api_fica_apenas_na_evidencia(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    service = service_for(container, store, EvidenceErrorAdapter())

    outcome = service.collect("demo")

    assert outcome.status is RunStatus.FAILED
    assert outcome.error == "API respondeu HTTP 500"
    run = store.list_runs(1)[0]
    assert run.error == "API respondeu HTTP 500"
    assert "12345678901" not in (run.error or "")
    assert run.evidence_path.endswith(f"{run.id:06d}-demo-error.json")
    document = json.loads(
        container.evidence.base_dir.joinpath(f"{run.id:06d}-demo-error.json").read_text(
            encoding="utf-8"
        )
    )
    assert document["payload"]["details"]["response_body"].startswith("CPF 12345678901")


def test_regularizada_ausente_reabre_ao_reaparecer(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    adapter = StaticAdapter([raw(1)])
    service = service_for(container, store, adapter)
    today = container.clock.today()

    assert service.collect("demo").status is RunStatus.SUCCESS
    adapter.items = []
    assert service.collect("demo").status is RunStatus.SUCCESS
    missing = store.list_pendencies(PendencyFilters(), today)
    assert missing[0].workflow_status is WorkflowStatus.REGULARIZADA

    adapter.items = [raw(1)]
    assert service.collect("demo").status is RunStatus.SUCCESS
    reopened = store.list_pendencies(PendencyFilters(), today)
    assert reopened[0].workflow_status is WorkflowStatus.DETECTADA
    detail = store.get_pendency_detail(reopened[0].id, today)
    assert detail is not None
    assert any(event.note == "Reapareceu na coleta" for event in detail.events)


def test_descartada_reaparece_sem_reabrir_e_registra_evento(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    adapter = StaticAdapter([raw(1)])
    service = service_for(container, store, adapter)
    today = container.clock.today()

    assert service.collect("demo").status is RunStatus.SUCCESS
    adapter.items = []
    assert service.collect("demo").status is RunStatus.SUCCESS
    views = store.list_pendencies(PendencyFilters(), today)
    container.pendency_service(store).update_status(
        views[0].id,
        WorkflowStatus.DESCARTADA,
        note="Duplicada",
    )

    adapter.items = [raw(1)]
    assert service.collect("demo").status is RunStatus.SUCCESS
    restored = store.list_pendencies(PendencyFilters(), today)
    assert restored[0].workflow_status is WorkflowStatus.DESCARTADA
    detail = store.get_pendency_detail(restored[0].id, today)
    assert detail is not None
    assert any(
        event.note == "Reapareceu após descarte; revisar manualmente" for event in detail.events
    )
