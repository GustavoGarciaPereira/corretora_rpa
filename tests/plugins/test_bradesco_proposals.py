from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from corretor.domain.enums import PendencyKind
from corretor.domain.errors import AdapterError, ValidationError
from corretor.plugins.bradesco.proposals import parse_proposals_html

FIXTURE = Path(__file__).parent / "fixtures" / "propostas_pendentes.html"


def test_mapeia_proposta_pendente() -> None:
    items = parse_proposals_html(FIXTURE.read_text(encoding="utf-8"))
    assert len(items) == 1
    item = items[0]
    assert item.kind is PendencyKind.PROPOSTA
    assert item.policy_number == "123-0000/123456789"
    assert item.insured_name == "Cliente Fictício"
    assert item.branch == "Individual"
    assert item.installment_number == 1
    assert item.due_date == date(2026, 10, 29)
    assert item.amount_cents == 155_818
    assert item.boleto_code == "20000000001"
    assert item.external_id == "123456789"
    assert item.producer == "12345"
    assert item.payment_method == "Boleto"
    assert item.adjusted_vigency == "22/10/2026 a 22/10/2027"
    assert item.insurer_status == "Processando nova chance"
    assert "Processando nova chance" in item.alerts


def test_tabela_vazia_e_valida() -> None:
    html = (
        '<table id="propostas-pendentes" data-qtd-propostas-pendentes="0"><tbody></tbody></table>'
    )
    assert parse_proposals_html(html) == []


def test_quantidade_divergente_falha() -> None:
    html = (
        '<table id="propostas-pendentes" data-qtd-propostas-pendentes="2"><tbody></tbody></table>'
    )
    with pytest.raises(AdapterError, match="divergente"):
        parse_proposals_html(html)


def test_sem_tabela_falha() -> None:
    with pytest.raises(AdapterError, match="não encontrada"):
        parse_proposals_html("<html><body>erro inesperado</body></html>")


def mutated_fixture() -> BeautifulSoup:
    return BeautifulSoup(FIXTURE.read_text(encoding="utf-8"), "html.parser")


def test_classes_e_ordem_de_colunas_nao_importam() -> None:
    soup = mutated_fixture()
    table = soup.find("table")
    assert table is not None
    for tag in table.find_all(True):
        tag.attrs.pop("class", None)
    for row in table.select("tbody tr[data-proposta]"):
        cells = row.find_all("td", recursive=False)
        for cell in cells:
            cell.extract()
        for cell in reversed(cells):
            row.append(cell)

    items = parse_proposals_html(str(soup))

    assert len(items) == 1
    assert items[0].policy_number == "123-0000/123456789"
    assert items[0].due_date == date(2026, 10, 29)
    assert items[0].amount_cents == 155_818


def test_wrapper_extra_nao_quebra() -> None:
    html = (
        "<div class='painel'><section class='conteudo'>"
        + FIXTURE.read_text(encoding="utf-8")
        + "</section></div>"
    )

    items = parse_proposals_html(html)

    assert len(items) == 1
    assert items[0].insured_name == "Cliente Fictício"


def test_labels_de_cabecalho_alterados_nao_importam() -> None:
    soup = mutated_fixture()
    for header in soup.find_all("th"):
        header.string = "Rótulo alterado"

    items = parse_proposals_html(str(soup))

    assert len(items) == 1
    assert items[0].policy_number == "123-0000/123456789"


def test_fallback_por_classe_quando_id_muda() -> None:
    soup = mutated_fixture()
    table = soup.find("table")
    assert table is not None
    table["id"] = "outra-tabela"

    items = parse_proposals_html(str(soup))

    assert len(items) == 1
    assert items[0].policy_number == "123-0000/123456789"


def test_sem_nome_do_proponente_falha_explicitamente() -> None:
    soup = mutated_fixture()
    row = soup.select_one("tbody tr[data-proposta]")
    assert row is not None
    del row["data-nome-segurado"]

    with pytest.raises(ValidationError, match="nome do proponente"):
        parse_proposals_html(str(soup))


def test_linha_sem_data_proposta_nao_e_ignorada_em_silencio() -> None:
    soup = mutated_fixture()
    row = soup.select_one("tbody tr[data-proposta]")
    assert row is not None
    del row["data-proposta"]
    row.attrs.pop("data-codigo-proponente", None)

    with pytest.raises(AdapterError, match="divergente"):
        parse_proposals_html(str(soup))
