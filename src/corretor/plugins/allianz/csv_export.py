from __future__ import annotations

import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from corretor.domain.entities import RawInstallment
from corretor.domain.enums import PendencyKind
from corretor.domain.errors import AdapterError, ValidationError

REQUIRED_COLUMNS = (
    "RECIBO",
    "RAMO",
    "RAMO_BR",
    "MODALIDADE",
    "VENCIMENTO",
    "APOLICE",
    "PARCELA",
    "TOT_PARCELAS",
    "POL_SUSEP",
    "NR_ADESAO",
    "ENDO_SUSEP",
    "PREMIO_TOTAL",
    "CD_FILIAL",
    "DS_FILIAL",
    "CD_CORRETOR",
    "DS_CORRETOR",
    "SEGURADO",
    "DT_PREV_CANC",
)

MODALITY_LABELS = {
    "CCR": "Boleto",
    "DEB": "Débito em Conta",
}


def parse_export(text: str, *, ramo_label: str = "") -> list[RawInstallment]:
    """Converte o CSV do ``GerarArquivoServlet`` em parcelas normalizadas.

    O arquivo tem um preâmbulo, uma linha de cabeçalho e uma linha por parcela.
    O parser localiza o cabeçalho por texto, valida as colunas obrigatórias e
    falha explicitamente em qualquer inconsistência.
    """
    lines = _normalize_lines(text)
    if not lines:
        raise AdapterError("CSV da Allianz vazio")

    header_index = next(
        (
            index
            for index, line in enumerate(lines)
            if {"RECIBO", "POL_SUSEP"} <= set(_read_row(line))
        ),
        None,
    )
    if header_index is None:
        raise AdapterError("cabeçalho do CSV da Allianz não encontrado")

    preamble = "\n".join(lines[:header_index]).upper()
    if "PARCELAS INADIMPLENTES" not in preamble:
        raise AdapterError("CSV da Allianz não é de parcelas inadimplentes")

    headers = _read_row(lines[header_index])
    if len(set(headers)) != len(headers):
        raise AdapterError("cabeçalho duplicado no CSV da Allianz")
    missing = [column for column in REQUIRED_COLUMNS if column not in headers]
    if missing:
        raise AdapterError("colunas ausentes no CSV da Allianz: " + ", ".join(missing))

    items: list[RawInstallment] = []
    seen: set[tuple[str, int, date]] = set()
    for row in _read_rows(lines, header_index + 1, len(headers)):
        values = {header: _clean(row[index]) for index, header in enumerate(headers)}
        if not any(values.values()):
            continue
        item = _parse_row(values, ramo_label=ramo_label)
        key = (item.policy_number, item.installment_number, item.due_date)
        if key in seen:
            raise AdapterError("registro duplicado no CSV da Allianz")
        seen.add(key)
        items.append(item)

    return items


def parse_date_br(value: str) -> date:
    text = _clean(value)
    try:
        return datetime.strptime(text, "%d/%m/%Y").date()
    except ValueError as exc:
        raise ValidationError("data inválida no CSV da Allianz") from exc


def parse_brl_cents(value: str) -> int:
    text = _clean(value).replace("R$", "").replace(" ", "")
    if not text:
        raise ValidationError("valor vazio no CSV da Allianz")

    negative = text.startswith("-")
    if negative:
        text = text[1:]
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") == 1:
        whole, decimals = text.split(".", 1)
        if len(decimals) != 2:
            text = text.replace(".", "")
    else:
        text = text.replace(".", "")

    try:
        amount = Decimal(text) * 100
    except InvalidOperation as exc:
        raise ValidationError("valor inválido no CSV da Allianz") from exc
    cents = int(amount)
    if amount != cents:
        raise ValidationError("valor com mais de duas casas no CSV da Allianz")
    return -cents if negative else cents


def strip_excel_guard(value: str) -> str:
    """Remove o invólucro ``="..."`` usado pelo Excel para preservar texto."""
    text = _clean(value)
    if len(text) >= 4 and text.startswith('="') and text.endswith('"'):
        return text[2:-1]
    return text


def _parse_row(values: dict[str, str], *, ramo_label: str) -> RawInstallment:
    recibo = strip_excel_guard(values["RECIBO"])
    ramo = strip_excel_guard(values["RAMO"])
    pol_susep = strip_excel_guard(values["POL_SUSEP"])
    adesao = strip_excel_guard(values["NR_ADESAO"]) or "0"
    endosso = strip_excel_guard(values["ENDO_SUSEP"]) or "000000"
    segurado = _clean(values["SEGURADO"])

    if not recibo:
        raise ValidationError("recibo vazio no CSV da Allianz")
    if not ramo.isdigit():
        raise ValidationError("ramo inválido no CSV da Allianz")
    if not pol_susep:
        raise ValidationError("apólice vazia no CSV da Allianz")
    if not segurado:
        raise ValidationError("segurado vazio no CSV da Allianz")

    parcela = _parse_positive_int(values["PARCELA"], "parcela")
    total_parcelas = _parse_positive_int(values["TOT_PARCELAS"], "total de parcelas")
    due_date = parse_date_br(values["VENCIMENTO"])
    amount_cents = parse_brl_cents(values["PREMIO_TOTAL"])
    deadline = parse_date_br(values["DT_PREV_CANC"]) if values["DT_PREV_CANC"] else None

    modalidade = strip_excel_guard(values["MODALIDADE"])
    payment_method = MODALITY_LABELS.get(modalidade.upper(), modalidade)
    producer = _clean(values["DS_CORRETOR"]) or _clean(values["CD_CORRETOR"])
    branch = _clean(ramo_label) or ramo
    external_id = (
        f"{recibo}|{strip_excel_guard(values['APOLICE'])}|{adesao}|{parcela}/{total_parcelas}"
    )

    return RawInstallment(
        policy_number=f"{ramo}-{pol_susep}/{adesao}/{endosso}",
        insured_name=segurado,
        branch=branch,
        installment_number=parcela,
        due_date=due_date,
        amount_cents=amount_cents,
        producer=producer,
        external_id=external_id,
        deadline=deadline,
        payment_method=payment_method,
        insurer_status="INADIMPLENTE",
        kind=PendencyKind.PARCELA,
    )


def _parse_positive_int(value: str, field: str) -> int:
    try:
        number = int(_clean(value))
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field} inválido no CSV da Allianz") from exc
    if number < 1:
        raise ValidationError(f"{field} deve ser >= 1 no CSV da Allianz")
    return number


def _normalize_lines(text: str) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return [line.lstrip("\ufeff") for line in normalized.split("\n") if line.strip()]


def _read_row(line: str) -> list[str]:
    return [_clean(value) for value in next(csv.reader(io.StringIO(line), delimiter=";"))]


def _read_rows(lines: list[str], start: int, expected: int):
    for line in lines[start:]:
        row = _read_row(line)
        if not any(row):
            continue
        if len(row) != expected:
            raise AdapterError(
                f"linha do CSV da Allianz com {len(row)} colunas; esperado {expected}"
            )
        yield row


def _clean(value: str) -> str:
    return str(value or "").strip()


__all__ = [
    "MODALITY_LABELS",
    "REQUIRED_COLUMNS",
    "parse_brl_cents",
    "parse_date_br",
    "parse_export",
    "strip_excel_guard",
]
