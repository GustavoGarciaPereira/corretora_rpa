from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from corretor.domain.entities import (
    AdapterFetchResult,
    AdapterManifest,
    PluginContext,
    RawInstallment,
)
from corretor.domain.enums import PendencyKind
from corretor.domain.errors import AdapterError, AdapterSessionExpired, ValidationError
from corretor.plugins.bradesco.adapter import BradescoAdapter

FIXTURE = Path(__file__).parent / "fixtures" / "propostas_pendentes.html"
PROPOSALS_HTML = FIXTURE.read_text(encoding="utf-8")


def manifest() -> AdapterManifest:
    return AdapterManifest(
        slug="bradesco",
        name="Bradesco Seguros",
        version="0.2.0",
        status="discovery",
        requires_session=True,
    )


def adapter() -> BradescoAdapter:
    return BradescoAdapter(
        manifest(),
        PluginContext(
            settings={
                "bradesco_collect_parcelas": True,
                "bradesco_collect_proposals": True,
                "bradesco_proposals_endpoint": "https://example.invalid/propostas",
                "bradesco_consulta_expressa_url": "https://example.invalid/consulta",
            }
        ),
    )


def parcela() -> RawInstallment:
    return RawInstallment(
        policy_number="186-515/55096461/0/1719178",
        insured_name="Cliente Fictício",
        branch="Cia 186 / Ramo 515",
        installment_number=15,
        due_date=date(2026, 11, 5),
        amount_cents=32_330,
        producer="12345",
        external_id="186|515|55096461|0|1719178|15",
    )


class FakeResponse:
    def __init__(self, text: str) -> None:
        self._text = text

    def text(self) -> str:
        return self._text


def test_duas_fontes_concluidas(monkeypatch) -> None:
    subject = adapter()
    monkeypatch.setattr(subject, "_reference_date", lambda: date(2026, 12, 6))
    monkeypatch.setattr(
        subject,
        "_collect_consulta_expressa",
        lambda context, window: [parcela()],
    )
    monkeypatch.setattr(
        subject,
        "_get",
        lambda context, url, accept: FakeResponse(PROPOSALS_HTML),
    )

    result = subject._collect_sources(object())

    assert result.completed_kinds == frozenset({PendencyKind.PARCELA, PendencyKind.PROPOSTA})
    assert len(result.items) == 2
    assert result.errors == ()
    assert result.is_partial is False
    window = result.window_for(PendencyKind.PARCELA)
    assert window is not None
    assert window.start == date(2026, 9, 7)
    assert window.end == date(2026, 12, 6)
    assert result.window_for(PendencyKind.PROPOSTA) is None


def test_parcelas_falham_e_propostas_concluem(monkeypatch) -> None:
    subject = adapter()

    def fail_parcelas(context, window):
        raise AdapterError("timeout")

    monkeypatch.setattr(subject, "_collect_consulta_expressa", fail_parcelas)
    monkeypatch.setattr(
        subject,
        "_get",
        lambda context, url, accept: FakeResponse(PROPOSALS_HTML),
    )

    result = subject._collect_sources(object())

    assert result.completed_kinds == frozenset({PendencyKind.PROPOSTA})
    assert len(result.items) == 1
    assert result.is_partial is True
    assert "prestações pendentes" in result.errors[0]
    assert result.window_for(PendencyKind.PARCELA) is None


def test_propostas_falham_e_parcelas_concluem(monkeypatch) -> None:
    subject = adapter()
    monkeypatch.setattr(
        subject,
        "_collect_consulta_expressa",
        lambda context, window: [parcela()],
    )

    def fail_proposals(context, url, accept):
        raise AdapterError("layout mudou")

    monkeypatch.setattr(subject, "_get", fail_proposals)

    result = subject._collect_sources(object())

    assert result.completed_kinds == frozenset({PendencyKind.PARCELA})
    assert len(result.items) == 1
    assert result.is_partial is True
    assert "propostas pendentes" in result.errors[0]
    assert result.window_for(PendencyKind.PARCELA) is not None


def test_todas_as_fontes_falham(monkeypatch) -> None:
    subject = adapter()

    def fail_parcelas(context, window):
        raise AdapterError("portal fora do ar")

    def fail_proposals(context, url, accept):
        raise AdapterError("portal fora do ar")

    monkeypatch.setattr(subject, "_collect_consulta_expressa", fail_parcelas)
    monkeypatch.setattr(subject, "_get", fail_proposals)

    with pytest.raises(AdapterError, match="portal fora do ar"):
        subject._collect_sources(object())


def test_sessao_expirada_aborta_a_coleta(monkeypatch) -> None:
    subject = adapter()

    def fail_parcelas(context, window):
        raise AdapterSessionExpired("sessão expirada")

    monkeypatch.setattr(subject, "_collect_consulta_expressa", fail_parcelas)

    with pytest.raises(AdapterSessionExpired):
        subject._collect_sources(object())


def test_erro_de_validacao_propaga(monkeypatch) -> None:
    subject = adapter()

    def fail_parcelas(context, window):
        raise ValidationError("linha inválida")

    monkeypatch.setattr(subject, "_collect_consulta_expressa", fail_parcelas)

    with pytest.raises(ValidationError):
        subject._collect_sources(object())


def test_fetch_pending_falha_quando_ha_fonte_parcial(monkeypatch) -> None:
    subject = adapter()
    monkeypatch.setattr(
        subject,
        "fetch_pending_report",
        lambda: AdapterFetchResult(
            items=(),
            completed_kinds=frozenset({PendencyKind.PROPOSTA}),
            errors=("prestações pendentes: timeout",),
        ),
    )

    with pytest.raises(AdapterError, match="coleta parcial"):
        subject.fetch_pending()
