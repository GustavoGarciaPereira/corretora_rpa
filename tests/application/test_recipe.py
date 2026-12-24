from __future__ import annotations

import copy

import pytest

from corretor.application.logic import (
    RECIPE_VERSION,
    parse_recipe,
    validate_selector,
)
from corretor.domain.enums import PendencyKind
from corretor.domain.errors import PluginError


def table_recipe() -> dict:
    columns = {}
    for field, headers in (
        ("policy_number", ["Apólice"]),
        ("insured_name", ["Segurado"]),
        ("branch", ["Ramo"]),
        ("installment_number", ["Parcela"]),
        ("due_date", ["Vencimento"]),
        ("amount_cents", ["Valor"]),
    ):
        columns[field] = {"headers": headers}
    return {
        "version": RECIPE_VERSION,
        "kind": "PARCELA",
        "source": {
            "url": "https://portal.example.invalid/parcelas",
            "wait_for": ["table[data-testid='parcelas']"],
        },
        "table": {
            "selectors": ["table[data-testid='parcelas']", "section.resultados table"],
            "columns": columns,
        },
    }


def test_receita_de_tabela_valida_e_normaliza_cabecalhos() -> None:
    recipe = parse_recipe(table_recipe())

    assert recipe.version == 1
    assert recipe.kind is PendencyKind.PARCELA
    assert recipe.table is not None
    assert recipe.records is None
    assert recipe.source is not None
    assert recipe.source.url == "https://portal.example.invalid/parcelas"
    due = next(spec for spec in recipe.table.columns if spec.field == "due_date")
    assert due.headers == ("vencimento",)
    assert due.required is True


def test_receita_de_registros_valida_com_seletores_de_fallback() -> None:
    payload = {
        "version": 1,
        "kind": "PROPOSTA",
        "records": {
            "selectors": ["article[data-testid='parcela']", ".parcela"],
            "empty_text": ["Nenhuma parcela pendente"],
            "fields": {
                "policy_number": {"selectors": ["[data-field='policy']", "strong"]},
                "insured_name": {"selectors": [".segurado", "h3"]},
                "branch": {"selectors": [".ramo", "[data-field='branch']"]},
                "installment_number": {"selectors": [".parcela"]},
                "due_date": {"selectors": [".vencimento"]},
                "amount_cents": {"selectors": [".valor"]},
                "boleto_url": {
                    "selectors": ["a.boleto", "a[href]"],
                    "attributes": ["href"],
                    "required": False,
                },
            },
        },
    }

    recipe = parse_recipe(payload)

    assert recipe.kind is PendencyKind.PROPOSTA
    assert recipe.records is not None
    assert recipe.table is None
    assert recipe.records.empty_text == ("Nenhuma parcela pendente",)
    boleto = next(spec for spec in recipe.records.fields if spec.field == "boleto_url")
    assert boleto.required is False
    assert boleto.attributes == ("href",)


@pytest.mark.parametrize(
    ("selector", "message"),
    [
        ("td:nth-child(2)", "proibido"),
        ("tr:nth-of-type(1)", "proibido"),
        ("li:first-child", "proibido"),
        ("/html/body/table", "proibido"),
        ("//table/tr", "proibido"),
        ("div._ngcontent-abc", "proibido"),
    ],
)
def test_seletores_posicionais_ou_fragais_sao_rejeitados(selector: str, message: str) -> None:
    with pytest.raises(PluginError, match=message):
        validate_selector(selector, context="teste")


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda data: data.pop("version"), "versão"),
        (lambda data: data.update(version=99), "versão"),
        (lambda data: data.update(kind="INVALIDA"), "kind"),
        (lambda data: data["table"].update(selectors=[]), "não pode ser vazio"),
        (lambda data: data["table"].update(selectors=["/table"]), "proibido"),
        (lambda data: data["table"]["columns"].pop("due_date"), "obrigatório"),
        (lambda data: data["table"]["columns"]["due_date"].pop("headers"), "obrigatório"),
        (lambda data: data["table"]["columns"]["due_date"].update(required=False), "obrigatório"),
        (lambda data: data["table"]["columns"].update(extra={"headers": ["X"]}), "desconhecido"),
        (
            lambda data: data["table"]["columns"]["due_date"].update(
                headers=["Vencimento"], selectors=["td:nth-child(5)"]
            ),
            "proibido",
        ),
        (lambda data: data.update(table=None), "exatamente uma"),
        (lambda data: data.update(records={}), "exatamente uma"),
        (lambda data: data["source"].update(timeout_ms=10), "timeout_ms"),
        (lambda data: data["table"].update(unknown_key=True), "desconhecida"),
    ],
)
def test_receita_invalida_falha_explicitamente(mutation, message: str) -> None:
    data = copy.deepcopy(table_recipe())

    mutation(data)

    with pytest.raises(PluginError, match=message):
        parse_recipe(data)


def test_records_exige_seletores_por_campo() -> None:
    payload = {
        "version": 1,
        "records": {
            "selectors": [".item"],
            "fields": {
                "policy_number": {"selectors": [".policy"]},
                "insured_name": {"selectors": [".insured"]},
                "branch": {"selectors": [".branch"]},
                "installment_number": {"selectors": [".number"]},
                "due_date": {"selectors": [".due"]},
                "amount_cents": {},
            },
        },
    }

    with pytest.raises(PluginError, match="selectors"):
        parse_recipe(payload)
