from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from corretor.domain.enums import PendencyKind
from corretor.domain.errors import AdapterError, ValidationError
from corretor.plugins.bradesco.consulta_expressa import (
    format_query_date,
    parse_prestacoes_html,
    window_for,
)

FIXTURE = Path(__file__).parent / "fixtures" / "prestacoes_pendentes.html"


def fixture_html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def visible_table(soup: BeautifulSoup):
    return soup.find_all("table")[0]


def test_mapeia_prestacoes_visiveis() -> None:
    items = parse_prestacoes_html(fixture_html())

    assert len(items) == 2
    first = items[0]
    assert first.kind is PendencyKind.PARCELA
    assert first.policy_number == "186-515/55096461/0/1719178"
    assert first.insured_name == "Cliente Fictício Um"
    assert first.branch == "Cia 186 / Ramo 515"
    assert first.installment_number == 15
    assert first.due_date == date(2026, 11, 5)
    assert first.amount_cents == 32_330
    assert first.producer == "12345"
    assert first.external_id == "186|515|55096461|0|1719178|15"

    second = items[1]
    assert second.policy_number == "244-927/113885/0/0"
    assert second.amount_cents == 124_828
    assert second.installment_number == 4


def test_tabela_oculta_nao_duplica() -> None:
    items = parse_prestacoes_html(fixture_html())
    keys = {(item.policy_number, item.installment_number) for item in items}
    assert len(items) == 2
    assert len(keys) == 2


def test_colunas_reordenadas_nao_importam() -> None:
    soup = BeautifulSoup(fixture_html(), "html.parser")
    table = visible_table(soup)
    for row in table.find_all("tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        for cell in cells:
            cell.extract()
        for cell in reversed(cells):
            row.append(cell)

    items = parse_prestacoes_html(str(soup))

    assert len(items) == 2
    assert items[0].policy_number == "186-515/55096461/0/1719178"
    assert items[0].amount_cents == 32_330
    assert items[1].due_date == date(2026, 11, 8)


def test_coluna_extra_e_wrapper_nao_quebram() -> None:
    soup = BeautifulSoup(fixture_html(), "html.parser")
    table = visible_table(soup)
    for row in table.find_all("tr"):
        if row.find("th"):
            extra = soup.new_tag("th")
            extra.string = "Coluna extra"
        else:
            extra = soup.new_tag("td")
            extra.string = "ignorar"
        row.append(extra)

    items = parse_prestacoes_html(f"<div class='wrapper'>{soup}</div>")

    assert len(items) == 2
    assert items[0].insured_name == "Cliente Fictício Um"
    assert items[1].amount_cents == 124_828


def test_tabela_oculta_e_fallback_quando_visivel_some() -> None:
    soup = BeautifulSoup(fixture_html(), "html.parser")
    visible_table(soup).decompose()

    items = parse_prestacoes_html(str(soup))

    assert len(items) == 2
    assert items[0].policy_number == "186-515/55096461/0/1719178"
    assert items[1].policy_number == "244-927/113885/0/0"


def test_tabela_visivel_vazia_usa_oculta_com_dados() -> None:
    soup = BeautifulSoup(fixture_html(), "html.parser")
    table = visible_table(soup)
    for row in table.find_all("tr")[1:]:
        row.decompose()

    items = parse_prestacoes_html(str(soup))

    assert len(items) == 2
    assert items[0].policy_number == "186-515/55096461/0/1719178"


def test_tabela_vazia_e_valida() -> None:
    soup = BeautifulSoup(fixture_html(), "html.parser")
    table = visible_table(soup)
    for row in table.find_all("tr")[1:]:
        row.decompose()
    hidden = soup.find("div", {"id": "div-id-prestacoes-pendentes"})
    assert hidden is not None
    hidden.decompose()

    assert parse_prestacoes_html(str(soup)) == []


def test_mensagem_de_vazio_e_aceita() -> None:
    html = "<html><body>Não existem prestações pendentes para o período.</body></html>"
    assert parse_prestacoes_html(html) == []


def test_sem_tabela_e_sem_mensagem_falha() -> None:
    with pytest.raises(AdapterError, match="não encontrada"):
        parse_prestacoes_html("<html><body>Erro inesperado</body></html>")


def test_cabecalho_obrigatorio_ausente_falha() -> None:
    soup = BeautifulSoup(fixture_html(), "html.parser")
    table = visible_table(soup)
    for header in table.find_all("th"):
        if header.get_text(" ", strip=True) == "Valor prêmio.":
            header.decompose()
    hidden = soup.find("div", {"id": "div-id-prestacoes-pendentes"})
    assert hidden is not None
    hidden.decompose()

    with pytest.raises(AdapterError, match="não encontrada"):
        parse_prestacoes_html(str(soup))


def test_valor_invalido_falha_explicitamente() -> None:
    soup = BeautifulSoup(fixture_html(), "html.parser")
    row = visible_table(soup).find_all("tr")[1]
    cells = row.find_all("td", recursive=False)
    cells[9].string = "abc"

    with pytest.raises(ValidationError, match="valor"):
        parse_prestacoes_html(str(soup))


def test_valor_com_moeda_e_milhar() -> None:
    soup = BeautifulSoup(fixture_html(), "html.parser")
    row = visible_table(soup).find_all("tr")[1]
    cells = row.find_all("td", recursive=False)
    cells[9].string = "R$ 1.234,56"

    items = parse_prestacoes_html(str(soup))

    assert items[0].amount_cents == 123_456


def test_producer_ausente_fica_vazio() -> None:
    html = fixture_html().replace("Código do corretor: 12345", "")
    items = parse_prestacoes_html(html)
    assert items[0].producer == ""


def test_format_query_date() -> None:
    assert format_query_date(date(2026, 12, 6)) == "06122026"


def test_window_for() -> None:
    window = window_for(date(2026, 12, 6), 90)
    assert window.start == date(2026, 9, 7)
    assert window.end == date(2026, 12, 6)
    assert window.contains(date(2026, 11, 5))
    assert not window.contains(date(2026, 9, 6))
