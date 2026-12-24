from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from corretor.application.logic import parse_recipe
from corretor.domain.errors import AdapterError, ValidationError
from corretor.infrastructure.plugins import extract_recipe_items, load_recipe_file

RECIPE_PLUGIN = Path(__file__).parent / "fixtures" / "recipes" / "recipe_porto"
RECIPE = RECIPE_PLUGIN / "recipe.yaml"
FIXTURE_HTML = RECIPE_PLUGIN / "parcelas.html"


def fixture_html() -> str:
    return FIXTURE_HTML.read_text(encoding="utf-8")


def test_extrai_tabela_por_cabecalho() -> None:
    recipe = load_recipe_file(RECIPE)

    items = extract_recipe_items(recipe, fixture_html())

    assert len(items) == 2
    first, second = items
    assert first.policy_number == "000111-01/2026"
    assert first.insured_name == "Cliente Fictício Alfa"
    assert first.branch == "AUTO"
    assert first.installment_number == 3
    assert first.due_date.isoformat() == "2027-01-10"
    assert first.amount_cents == 123_456
    assert first.producer == "Ana"
    assert first.boleto_url == "https://portal.example.invalid/boleto/1"
    assert first.external_id == "POR-1"
    assert second.policy_number == "000222-01/2026"
    assert second.amount_cents == 45_000
    assert second.producer == ""
    assert second.boleto_url == ""


def test_mutacao_de_ordem_de_colunas_preserva_extracao() -> None:
    recipe = load_recipe_file(RECIPE)
    html = fixture_html()
    reordered = html.replace(
        "<th>Apólice</th>\n            <th>Segurado</th>",
        "<th>Segurado</th>\n            <th>Apólice</th>",
    )
    reordered = reordered.replace(
        "<td>000111-01/2026</td>\n            <td>Cliente Fictício Alfa</td>",
        "<td>Cliente Fictício Alfa</td>\n            <td>000111-01/2026</td>",
    ).replace(
        "<td>000222-01/2026</td>\n            <td>Cliente Fictício Beta</td>",
        "<td>Cliente Fictício Beta</td>\n            <td>000222-01/2026</td>",
    )

    assert extract_recipe_items(recipe, reordered) == extract_recipe_items(recipe, html)


def test_mutacao_de_classe_usa_seletor_de_fallback() -> None:
    recipe = load_recipe_file(RECIPE)
    table = replace(
        recipe.table,
        selectors=("table.old-grid", "table#parcelas"),
    )
    mutated = replace(recipe, table=table)
    html = fixture_html().replace(
        'data-testid="parcelas-pendentes" class="grid"',
        'id="parcelas" class="grid-v2"',
    )

    items = extract_recipe_items(mutated, html)

    assert [item.policy_number for item in items] == ["000111-01/2026", "000222-01/2026"]


def test_mutacao_de_wrappers_e_labels_de_fallback_preserva_extracao() -> None:
    recipe = load_recipe_file(RECIPE)
    html = fixture_html()
    html = html.replace("<main>", '<main><section class="resultados"><div class="extra-wrapper">')
    html = html.replace("</main>", "</div></section></main>")
    html = html.replace(
        '<table data-testid="parcelas-pendentes" class="grid">',
        '<table class="grid">',
    )
    html = html.replace("table[data-testid='parcelas-pendentes']", "table")
    html = html.replace(
        '<td><a href="https://portal.example.invalid/boleto/1">Abrir</a></td>',
        '<td><span><a href="https://portal.example.invalid/boleto/1">Abrir</a></span></td>',
    )
    for old, new in (
        ("<th>Apólice</th>", "<th>Proposta</th>"),
        ("<th>Segurado</th>", "<th>Nome do segurado</th>"),
        ("<th>Ramo</th>", "<th>Produto</th>"),
        ("<th>Parcela</th>", "<th>Nº da parcela</th>"),
        ("<th>Vencimento</th>", "<th>Data de vencimento</th>"),
        ("<th>Valor (R$)</th>", "<th>Valor</th>"),
        ("<th>Produtor</th>", "<th>Corretor</th>"),
        ("<th>ID externo</th>", "<th>Código</th>"),
    ):
        html = html.replace(old, new)

    wrapper_recipe = replace(
        recipe,
        table=replace(
            recipe.table,
            selectors=("section.resultados table",),
        ),
    )
    items = extract_recipe_items(wrapper_recipe, html)

    assert len(items) == 2
    assert items[0].due_date.isoformat() == "2027-01-10"
    assert items[0].boleto_url == "https://portal.example.invalid/boleto/1"
    assert items[0].external_id == "POR-1"


def test_mutacao_de_label_obrigatorio_desconhecido_falha_explicitamente() -> None:
    recipe = load_recipe_file(RECIPE)
    html = fixture_html().replace("<th>Vencimento</th>", "<th>Vencimento X</th>")

    with pytest.raises(AdapterError, match="obrigatória"):
        extract_recipe_items(recipe, html)


def test_tabela_ausente_falha_em_vez_de_retornar_lista_vazia() -> None:
    recipe = load_recipe_file(RECIPE)

    with pytest.raises(AdapterError, match="tabela"):
        extract_recipe_items(recipe, "<html><body><p>Portal mudou</p></body></html>")


def test_tabela_valida_sem_linhas_retorna_snapshot_vazio() -> None:
    recipe = load_recipe_file(RECIPE)
    html = fixture_html()
    start = html.index("<tbody>")
    end = html.index("</tbody>") + len("</tbody>")
    empty = html[:start] + "<tbody></tbody>" + html[end:]

    assert extract_recipe_items(recipe, empty) == []


def test_valores_invalidos_falham_com_validacao() -> None:
    recipe = load_recipe_file(RECIPE)

    bad_date = fixture_html().replace("10/01/2027", "32/13/2027")
    with pytest.raises(ValidationError, match="vencimento"):
        extract_recipe_items(recipe, bad_date)

    bad_amount = fixture_html().replace("R$ 1.234,56", "abc")
    with pytest.raises(ValidationError, match="valor"):
        extract_recipe_items(recipe, bad_amount)

    duplicate = (
        fixture_html()
        .replace("000222-01/2026", "000111-01/2026")
        .replace(
            "<td>7</td>\n            <td>15/02/2027</td>",
            "<td>3</td>\n            <td>10/01/2027</td>",
        )
    )
    with pytest.raises(ValidationError, match="duplicada"):
        extract_recipe_items(recipe, duplicate)


def test_linha_com_colunas_diferentes_falha() -> None:
    recipe = load_recipe_file(RECIPE)
    html = fixture_html().replace("<td>POR-2</td>", "")

    with pytest.raises(AdapterError, match="colunas"):
        extract_recipe_items(recipe, html)


def test_records_com_fallback_e_estado_vazio() -> None:
    recipe = parse_recipe(
        {
            "version": 1,
            "records": {
                "selectors": ["article.parcela-old", "article[data-testid='parcela']"],
                "empty_text": ["Nenhuma parcela pendente"],
                "fields": {
                    "policy_number": {"selectors": [".old-policy", "[data-field='policy']"]},
                    "insured_name": {"selectors": [".insured", "h3"]},
                    "branch": {"selectors": [".branch", "[data-field='branch']"]},
                    "installment_number": {"selectors": ["[data-field='installment']"]},
                    "due_date": {"selectors": ["[data-field='due']"]},
                    "amount_cents": {"selectors": ["[data-field='amount']"]},
                },
            },
        }
    )
    html = """
    <html><body>
      <section class="cards">
        <div class="wrapper">
          <article data-testid="parcela">
            <span data-field="policy">000333-01/2026</span>
            <h3>Cliente Fictício Gama</h3>
            <span data-field="branch">AUTO</span>
            <span data-field="installment">2</span>
            <span data-field="due">20/03/2027</span>
            <span data-field="amount">R$ 99,90</span>
          </article>
        </div>
      </section>
    </body></html>
    """

    items = extract_recipe_items(recipe, html)

    assert len(items) == 1
    assert items[0].policy_number == "000333-01/2026"
    assert items[0].insured_name == "Cliente Fictício Gama"
    assert items[0].amount_cents == 9_990
    assert extract_recipe_items(recipe, "<html><body>Nenhuma parcela pendente</body></html>") == []
    with pytest.raises(AdapterError, match="nenhum registro"):
        extract_recipe_items(recipe, "<html><body>Portal mudou</body></html>")
