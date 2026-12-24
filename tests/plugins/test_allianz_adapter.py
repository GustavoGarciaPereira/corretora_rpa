from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from corretor.domain.entities import AdapterManifest, PluginContext
from corretor.domain.enums import PendencyKind
from corretor.domain.errors import AdapterError, AdapterSessionExpired
from corretor.plugins.allianz.adapter import (
    AllianzAdapter,
    PlaywrightError,
    TotalsRow,
    totals_row_from_cells,
)
from corretor.plugins.allianz.csv_export import parse_export

FIXTURE = Path(__file__).parent / "fixtures" / "allianz_parcelas.txt"
RAMO_LABEL = "1211 - Automóvel"
TOTALS_HEADERS = [
    "Cd.Corretor",
    "Ramo",
    "Ramo BR",
    "Qtd.Apólices",
    "Qtd.Pcs.",
    "Prêmio",
    "Comissão",
    "",
]
TOTALS_CELLS = ["0000000", RAMO_LABEL, "31", "3", "3", "600,00", "0,00", ""]


def manifest() -> AdapterManifest:
    return AdapterManifest(
        slug="allianz",
        name="Allianz Seguros",
        version="0.1.0",
        status="discovery",
        requires_session=True,
    )


def adapter(state_path: Path | None = None) -> AllianzAdapter:
    return AllianzAdapter(
        manifest(),
        PluginContext(
            settings={
                "allianz_state_path": str(state_path or Path("/tmp/opencode/allianz-test.json")),
            }
        ),
    )


def fixture_text() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def totals_row() -> TotalsRow:
    return totals_row_from_cells(TOTALS_HEADERS, TOTALS_CELLS)


def parsed_items():
    return parse_export(fixture_text(), ramo_label=RAMO_LABEL)


class FakePage:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeContext:
    def __init__(self) -> None:
        self.page = FakePage()

    def new_page(self) -> FakePage:
        return self.page


class FakeResponse:
    def __init__(
        self,
        *,
        status: int = 200,
        url: str = "https://example.invalid/export",
        content_type: str = "application/vnd.ms-excel",
        body: bytes = b"",
    ) -> None:
        self.status = status
        self.url = url
        self.headers = {"content-type": content_type}
        self._body = body

    def body(self) -> bytes:
        return self._body


class FakeRequest:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.calls: list[dict] = []

    def get(self, url: str, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return self.response


class FakeRequestContext:
    def __init__(self, response: FakeResponse) -> None:
        self.request = FakeRequest(response)


def test_totais_por_cabecalho() -> None:
    row = totals_row()

    assert row.label == RAMO_LABEL
    assert row.ramo == "1211"
    assert row.ramo_br == "31"
    assert row.qtd_apolices == 3
    assert row.qtd_parcelas == 3
    assert row.premio_cents == 60_000


def test_totais_sem_coluna_obrigatoria_falha() -> None:
    headers = [header for header in TOTALS_HEADERS if header != "Prêmio"]
    cells = [
        cell
        for header, cell in zip(TOTALS_HEADERS, TOTALS_CELLS, strict=True)
        if header != "Prêmio"
    ]

    with pytest.raises(AdapterError, match="colunas ausentes"):
        totals_row_from_cells(headers, cells)


def test_totais_com_ramo_invalido_falha() -> None:
    cells = list(TOTALS_CELLS)
    cells[1] = "Automóvel"

    with pytest.raises(AdapterError, match="ramo inválido"):
        totals_row_from_cells(TOTALS_HEADERS, cells)


def test_valida_quantidade_e_soma() -> None:
    subject = adapter()
    items = parsed_items()

    subject._validate_totals(totals_row(), items)

    with pytest.raises(AdapterError, match="quantidade"):
        subject._validate_totals(
            TotalsRow(
                label=RAMO_LABEL,
                ramo="1211",
                ramo_br="31",
                qtd_apolices=3,
                qtd_parcelas=2,
                premio_cents=60_000,
            ),
            items,
        )

    with pytest.raises(AdapterError, match="soma"):
        subject._validate_totals(
            TotalsRow(
                label=RAMO_LABEL,
                ramo="1211",
                ramo_br="31",
                qtd_apolices=3,
                qtd_parcelas=3,
                premio_cents=1,
            ),
            items,
        )


def test_coleta_completa_um_ramo(monkeypatch) -> None:
    subject = adapter()
    context = FakeContext()
    monkeypatch.setattr(subject, "_load_totals", lambda page: [totals_row()])
    monkeypatch.setattr(subject, "_filter_identity", lambda page: ("susep-teste", "corretor-teste"))
    monkeypatch.setattr(
        subject,
        "_fetch_export",
        lambda context, susep, corretor, row: fixture_text(),
    )

    result = subject._collect_sources(context)

    assert result.completed_kinds == frozenset({PendencyKind.PARCELA})
    assert len(result.items) == 3
    assert result.errors == ()
    assert context.page.closed is True


def test_coleta_sem_ramos_e_valida(monkeypatch) -> None:
    subject = adapter()
    context = FakeContext()
    monkeypatch.setattr(subject, "_load_totals", lambda page: [])

    result = subject._collect_sources(context)

    assert result.items == ()
    assert result.completed_kinds == frozenset({PendencyKind.PARCELA})
    assert result.errors == ()
    assert context.page.closed is True


def test_falha_de_um_ramo_derruba_a_coleta(monkeypatch) -> None:
    subject = adapter()
    context = FakeContext()
    monkeypatch.setattr(subject, "_load_totals", lambda page: [totals_row()])
    monkeypatch.setattr(subject, "_filter_identity", lambda page: ("susep-teste", "corretor-teste"))

    def fail_export(context, susep, corretor, row):
        raise AdapterError("timeout no export")

    monkeypatch.setattr(subject, "_fetch_export", fail_export)

    with pytest.raises(AdapterError, match="ramo"):
        subject._collect_sources(context)
    assert context.page.closed is True


def test_sessao_expirada_ao_carregar_totais(monkeypatch) -> None:
    subject = adapter()
    context = FakeContext()

    def fail(page):
        raise AdapterSessionExpired("sessão expirada")

    monkeypatch.setattr(subject, "_load_totals", fail)

    with pytest.raises(AdapterSessionExpired):
        subject._collect_sources(context)
    assert context.page.closed is True


def test_fetch_pending_report_sem_sessao(tmp_path: Path) -> None:
    subject = adapter(tmp_path / "nao-existe.json")

    with pytest.raises(AdapterSessionExpired, match="não encontrada"):
        subject.fetch_pending_report()


def test_fetch_export_monta_url_e_le_csv() -> None:
    subject = adapter()
    body = fixture_text().encode("utf-8")
    context = FakeRequestContext(FakeResponse(body=body))

    text = subject._fetch_export(context, "susep-teste", "corretor-teste", totals_row())

    assert text == fixture_text()
    assert context.request.calls
    url = context.request.calls[0]["url"]
    query = parse_qs(urlsplit(url).query, keep_blank_values=True)
    assert query["ramo"] == ["1211"]
    assert query["ramoBR"] == ["31"]
    assert query["susep"] == ["susep-teste"]
    assert query["corretor"] == ["corretor-teste"]
    assert query["tipo"] == ["INA"]
    assert query["opcao"] == ["S2"]


def test_fetch_export_sessao_expirada() -> None:
    subject = adapter()
    context = FakeRequestContext(
        FakeResponse(status=302, url="https://www.allianznet.com.br/login")
    )

    with pytest.raises(AdapterSessionExpired):
        subject._fetch_export(context, "susep-teste", "corretor-teste", totals_row())


def test_fetch_export_html_de_login_e_sessao_expirada() -> None:
    subject = adapter()
    context = FakeRequestContext(
        FakeResponse(
            content_type="text/html",
            body=b"<html><body>Entre com seus dados</body></html>",
        )
    )

    with pytest.raises(AdapterSessionExpired):
        subject._fetch_export(context, "susep-teste", "corretor-teste", totals_row())


def test_fetch_export_html_de_checksum_e_sessao_expirada() -> None:
    subject = adapter()
    context = FakeRequestContext(
        FakeResponse(
            content_type="text/html",
            body="<html><body>Erro de validação de dados</body></html>".encode(),
        )
    )

    with pytest.raises(AdapterSessionExpired, match="Gestão → Financeiro"):
        subject._fetch_export(context, "susep-teste", "corretor-teste", totals_row())


def test_fetch_export_html_inesperado_falha() -> None:
    subject = adapter()
    context = FakeRequestContext(
        FakeResponse(content_type="text/html", body=b"<html><body>Erro</body></html>")
    )

    with pytest.raises(AdapterError, match="HTML"):
        subject._fetch_export(context, "susep-teste", "corretor-teste", totals_row())


def test_fetch_export_vazio_falha() -> None:
    subject = adapter()
    context = FakeRequestContext(FakeResponse(body=b""))

    with pytest.raises(AdapterError, match="vazia"):
        subject._fetch_export(context, "susep-teste", "corretor-teste", totals_row())


def test_fetch_export_http_erro_falha() -> None:
    subject = adapter()
    context = FakeRequestContext(FakeResponse(status=500, body=b"erro"))

    with pytest.raises(AdapterError, match="HTTP 500"):
        subject._fetch_export(context, "susep-teste", "corretor-teste", totals_row())


def test_csv_invalido_no_ramo_falha(monkeypatch) -> None:
    subject = adapter()
    context = FakeContext()
    monkeypatch.setattr(subject, "_load_totals", lambda page: [totals_row()])
    monkeypatch.setattr(subject, "_filter_identity", lambda page: ("susep-teste", "corretor-teste"))
    monkeypatch.setattr(
        subject,
        "_fetch_export",
        lambda context, susep, corretor, row: fixture_text().replace("100,00", "abc"),
    )

    with pytest.raises(AdapterError, match="ramo"):
        subject._collect_sources(context)


class FakeBody:
    def __init__(self, text: str) -> None:
        self.text = text

    def inner_text(self, timeout: int | None = None) -> str:
        return self.text


class FakeLoginPage:
    def __init__(self, url: str, title: str, body: str = "") -> None:
        self.url = url
        self._title = title
        self._body = body

    def title(self) -> str:
        return self._title

    def locator(self, selector: str) -> FakeBody:
        return FakeBody(self._body)


def test_reconhece_login_e_sessao_expirada_da_allianz() -> None:
    subject = adapter()

    assert subject._is_login_page(FakeLoginPage("https://www.allianznet.com.br/idp/", "Login"))
    assert subject._is_login_page(
        FakeLoginPage(
            "https://www.allianznet.com.br/drbl13/avencer/control.do",
            "Gestão de erros",
        )
    )
    assert not subject._is_login_page(
        FakeLoginPage(
            "https://www.allianznet.com.br/drbl13/avencer/control.do",
            "Parcelas Inadimplentes",
            "Recibo Parcela Apólice",
        )
    )


def test_reconhece_erro_de_checksum_e_orienta_menu() -> None:
    subject = adapter()
    page = FakeLoginPage(
        "https://www.allianznet.com.br/drwd00/SEATemplates/"
        "errServlet.jsp?err=error.checksum.validation",
        "Gestão de erros",
        "OCORREU O SEGUINTE ERRO: Erro de validação de dados",
    )

    assert subject._is_checksum_error(page) is True
    assert subject._is_login_page(page) is True
    assert "Gestão → Financeiro → Gestão de Parcelas" in str(subject._session_expired_error(page))


def test_pagina_normal_nao_e_erro_de_checksum() -> None:
    subject = adapter()
    page = FakeLoginPage(
        "https://www.allianznet.com.br/drbl13/avencer/control.do",
        "Parcelas Inadimplentes",
        "Recibo Parcela Apólice",
    )

    assert subject._is_checksum_error(page) is False


def test_sondagem_de_login_ignora_pagina_fechando() -> None:
    class ClosingPage:
        url = "https://www.allianznet.com.br/drbl13/avencer/control.do"

        def title(self) -> str:
            raise PlaywrightError("Target page, context or browser has been closed")

        def locator(self, selector: str):
            raise PlaywrightError("Target page, context or browser has been closed")

    subject = adapter()

    assert subject._is_login_page(ClosingPage()) is False
    assert subject._is_checksum_error(ClosingPage()) is False


def test_sondagem_de_login_nao_engole_erro_inesperado() -> None:
    class BrokenPage:
        url = "https://www.allianznet.com.br/drbl13/avencer/control.do"

        def title(self) -> str:
            raise RuntimeError("bug inesperado")

        def locator(self, selector: str):
            raise AssertionError("não deveria consultar o corpo")

    subject = adapter()

    with pytest.raises(RuntimeError, match="bug inesperado"):
        subject._is_login_page(BrokenPage())
