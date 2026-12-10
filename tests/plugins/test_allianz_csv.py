from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from corretor.domain.enums import PendencyKind
from corretor.domain.errors import AdapterError, ValidationError
from corretor.plugins.allianz.csv_export import (
    parse_brl_cents,
    parse_date_br,
    parse_export,
    strip_excel_guard,
)

FIXTURE = Path(__file__).parent / "fixtures" / "allianz_parcelas.txt"
RAMO_LABEL = "1211 - Automóvel"


def fixture_text() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def parse_fixture(text: str | None = None):
    return parse_export(text or fixture_text(), ramo_label=RAMO_LABEL)


def test_mapeia_parcelas_do_csv() -> None:
    items = parse_fixture()

    assert len(items) == 3
    first = items[0]
    assert first.kind is PendencyKind.PARCELA
    assert first.policy_number == "1211-000000000R000000000001/0/000000"
    assert first.insured_name == "SEGURADO TESTE UM"
    assert first.branch == RAMO_LABEL
    assert first.installment_number == 10
    assert first.due_date == date(2026, 12, 1)
    assert first.amount_cents == 10_000
    assert first.producer == "CORRETOR TESTE"
    assert first.external_id == "900000001|100000001|0|10/10"
    assert first.deadline == date(2027, 1, 1)
    assert first.payment_method == "Boleto"
    assert first.insurer_status == "INADIMPLENTE"


def test_modalidade_debito_e_valor_com_milhar() -> None:
    items = parse_fixture()

    third = items[2]
    assert third.payment_method == "Débito em Conta"
    assert third.amount_cents == 30_000
    assert third.due_date == date(2026, 12, 3)
    assert third.deadline == date(2027, 1, 3)


def test_strip_excel_guard() -> None:
    assert strip_excel_guard('="000000"') == "000000"
    assert strip_excel_guard('="000000000R000000000001"') == "000000000R000000000001"
    assert strip_excel_guard("000000") == "000000"
    assert strip_excel_guard("") == ""


def test_parse_brl_cents() -> None:
    assert parse_brl_cents("123,45") == 12_345
    assert parse_brl_cents("1.234,56") == 123_456
    assert parse_brl_cents("0,00") == 0
    assert parse_brl_cents("R$ 1.234,56") == 123_456
    with pytest.raises(ValidationError, match="valor"):
        parse_brl_cents("abc")


def test_parse_date_br() -> None:
    assert parse_date_br("08/12/2026") == date(2026, 12, 8)
    with pytest.raises(ValidationError, match="data"):
        parse_date_br("2026-12-08")


def test_colunas_reordenadas_nao_importam() -> None:
    lines = fixture_text().splitlines()
    header_index = next(i for i, line in enumerate(lines) if line.startswith("RECIBO;"))
    header = lines[header_index].split(";")
    data = [line.split(";") for line in lines[header_index + 1 :] if line.strip()]
    order = list(reversed(range(len(header))))
    reordered = (
        lines[:header_index]
        + [";".join(header[i] for i in order)]
        + [";".join(row[i] for i in order) for row in data]
    )

    items = parse_fixture("\n".join(reordered))

    assert len(items) == 3
    assert items[0].policy_number == "1211-000000000R000000000001/0/000000"
    assert items[1].amount_cents == 20_000
    assert items[2].due_date == date(2026, 12, 3)


def test_coluna_extra_e_ignorada() -> None:
    lines = fixture_text().splitlines()
    header_index = next(i for i, line in enumerate(lines) if line.startswith("RECIBO;"))
    extended = lines[:header_index] + [lines[header_index] + ";EXTRA"]
    extended += [line + ";ignorar" for line in lines[header_index + 1 :] if line.strip()]

    items = parse_fixture("\n".join(extended))

    assert len(items) == 3
    assert items[0].insured_name == "SEGURADO TESTE UM"


def test_export_vazio_com_cabecalho_e_valido() -> None:
    lines = fixture_text().splitlines()
    header_index = next(i for i, line in enumerate(lines) if line.startswith("RECIBO;"))
    empty = "\n".join(lines[: header_index + 1])

    assert parse_export(empty, ramo_label=RAMO_LABEL) == []


def test_cabecalho_ausente_falha() -> None:
    lines = fixture_text().splitlines()
    header_index = next(i for i, line in enumerate(lines) if line.startswith("RECIBO;"))
    without_header = "\n".join(lines[:header_index] + lines[header_index + 1 :])

    with pytest.raises(AdapterError, match="cabeçalho"):
        parse_export(without_header)


def test_coluna_obrigatoria_ausente_falha() -> None:
    lines = fixture_text().splitlines()
    header_index = next(i for i, line in enumerate(lines) if line.startswith("RECIBO;"))
    header = lines[header_index].split(";")
    position = header.index("SEGURADO")
    header = header[:position] + header[position + 1 :]
    data = []
    for line in lines[header_index + 1 :]:
        if not line.strip():
            continue
        row = line.split(";")
        data.append(";".join(row[:position] + row[position + 1 :]))

    with pytest.raises(AdapterError, match="colunas ausentes"):
        parse_export("\n".join(lines[:header_index] + [";".join(header)] + data))


def test_valor_invalido_falha_explicitamente() -> None:
    text = fixture_text().replace("100,00", "abc")

    with pytest.raises(ValidationError, match="valor"):
        parse_export(text, ramo_label=RAMO_LABEL)


def test_duplicado_falha_explicitamente() -> None:
    lines = fixture_text().splitlines()
    header_index = next(i for i, line in enumerate(lines) if line.startswith("RECIBO;"))
    duplicated = lines[: header_index + 1] + [lines[header_index + 1]] * 2

    with pytest.raises(AdapterError, match="duplicado"):
        parse_export("\n".join(duplicated), ramo_label=RAMO_LABEL)


def test_linha_com_colunas_diferentes_falha() -> None:
    lines = fixture_text().splitlines()
    header_index = next(i for i, line in enumerate(lines) if line.startswith("RECIBO;"))
    broken = lines[: header_index + 1] + [lines[header_index + 1].rsplit(";", 1)[0]]

    with pytest.raises(AdapterError, match="colunas"):
        parse_export("\n".join(broken), ramo_label=RAMO_LABEL)


def test_tipo_diferente_falha() -> None:
    text = fixture_text().replace("PARCELAS INADIMPLENTES", "PROPOSTAS PENDENTES")

    with pytest.raises(AdapterError, match="parcelas inadimplentes"):
        parse_export(text, ramo_label=RAMO_LABEL)


def test_bom_e_crlf_sao_aceitos() -> None:
    text = "\ufeff" + fixture_text().replace("\n", "\r\n")

    items = parse_export(text, ramo_label=RAMO_LABEL)

    assert len(items) == 3
    assert items[0].amount_cents == 10_000
