from __future__ import annotations

from pathlib import Path

import pytest

from corretor.domain.entities import AdapterFetchResult, AdapterManifest, PluginContext
from corretor.domain.enums import PendencyKind
from corretor.domain.errors import AdapterError, AdapterSessionExpired
from corretor.plugins.bradesco.adapter import BradescoAdapter

FIXTURE = Path(__file__).parent / "fixtures" / "propostas_pendentes.html"
PROPOSALS_HTML = FIXTURE.read_text(encoding="utf-8")


def manifest() -> AdapterManifest:
    return AdapterManifest(
        slug="bradesco",
        name="Bradesco Seguros",
        version="0.1.0",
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
            }
        ),
    )


def parcelas_payload() -> dict:
    return {
        "situacaoSistemas": {"sistemasDisponiveis": True, "mensagem": ""},
        "parcelas": [
            {
                "idParcela": 987,
                "segurado": {"nome": "Cliente Fictício", "cpfCnpj": "00000000000"},
                "corretor": {"codigo": "12345"},
                "sucursal": "637",
                "agenciaProdutora": "0000",
                "apolice": 637077119,
                "item": 1,
                "endosso": "00",
                "prestacao": "5",
                "pagamento": "Boleto",
                "premio": 123.45,
                "vencimento": "10/11/2026",
                "ramoSeguro": 990,
                "modalidade": "Auto",
            }
        ],
    }


class FakeResponse:
    def __init__(self, payload: dict | None = None, text: str = "") -> None:
        self.payload = payload
        self._text = text

    def json(self) -> dict:
        if self.payload is None:
            raise ValueError("sem JSON")
        return self.payload

    def text(self) -> str:
        return self._text


def test_duas_fontes_concluidas(monkeypatch) -> None:
    subject = adapter()

    def fake_get(context, url: str, accept: str):
        if accept == "application/json":
            return FakeResponse(payload=parcelas_payload())
        return FakeResponse(text=PROPOSALS_HTML)

    monkeypatch.setattr(subject, "_get", fake_get)

    result = subject._collect_sources(object())

    assert result.completed_kinds == frozenset({PendencyKind.PARCELA, PendencyKind.PROPOSTA})
    assert len(result.items) == 2
    assert result.errors == ()


def test_parcelas_falham_e_propostas_concluem(monkeypatch) -> None:
    subject = adapter()

    def fake_get(context, url: str, accept: str):
        if accept == "application/json":
            raise AdapterError("timeout")
        return FakeResponse(text=PROPOSALS_HTML)

    monkeypatch.setattr(subject, "_get", fake_get)

    result = subject._collect_sources(object())

    assert result.completed_kinds == frozenset({PendencyKind.PROPOSTA})
    assert len(result.items) == 1
    assert "parcelas em atraso" in result.errors[0]


def test_propostas_falham_e_parcelas_concluem(monkeypatch) -> None:
    subject = adapter()

    def fake_get(context, url: str, accept: str):
        if accept == "text/html":
            raise AdapterError("layout mudou")
        return FakeResponse(payload=parcelas_payload())

    monkeypatch.setattr(subject, "_get", fake_get)

    result = subject._collect_sources(object())

    assert result.completed_kinds == frozenset({PendencyKind.PARCELA})
    assert len(result.items) == 1
    assert "propostas pendentes" in result.errors[0]


def test_todas_as_fontes_falham(monkeypatch) -> None:
    subject = adapter()

    def fake_get(context, url: str, accept: str):
        raise AdapterError("portal fora do ar")

    monkeypatch.setattr(subject, "_get", fake_get)

    with pytest.raises(AdapterError, match="portal fora do ar"):
        subject._collect_sources(object())


def test_sessao_expirada_aborta_a_coleta(monkeypatch) -> None:
    subject = adapter()

    def fake_get(context, url: str, accept: str):
        raise AdapterSessionExpired("sessão expirada")

    monkeypatch.setattr(subject, "_get", fake_get)

    with pytest.raises(AdapterSessionExpired):
        subject._collect_sources(object())


def test_fetch_pending_falha_quando_ha_fonte_parcial(monkeypatch) -> None:
    subject = adapter()
    monkeypatch.setattr(
        subject,
        "fetch_pending_report",
        lambda: AdapterFetchResult(
            items=(),
            completed_kinds=frozenset({PendencyKind.PROPOSTA}),
            errors=("parcelas em atraso: timeout",),
        ),
    )

    with pytest.raises(AdapterError, match="coleta parcial"):
        subject.fetch_pending()
