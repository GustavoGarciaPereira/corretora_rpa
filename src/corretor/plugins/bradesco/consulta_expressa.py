from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from bs4 import BeautifulSoup, Tag

from corretor.domain.entities import FetchWindow, RawInstallment
from corretor.domain.enums import PendencyKind
from corretor.domain.errors import AdapterError, ValidationError

_REQUIRED_HEADERS = frozenset(
    {
        "company",
        "branch",
        "policy",
        "item",
        "endorsement",
        "insured",
        "installment",
        "amount",
        "due_date",
    }
)

_HEADER_MAP = {
    "cia": "company",
    "companhia": "company",
    "ramo": "branch",
    "apolice": "policy",
    "item": "item",
    "endosso": "endorsement",
    "segurado": "insured",
    "prest": "installment",
    "prestacao": "installment",
    "valor premio": "amount",
    "data venc": "due_date",
    "data vencimento": "due_date",
    "dias pendentes": "days",
}

_EMPTY_MARKERS = (
    "nao existe",
    "não existe",
    "nenhuma presta",
    "sem presta",
    "não há presta",
    "nao ha presta",
    "não foram encontradas",
    "nao foram encontradas",
)


def _normalize(value: str) -> str:
    text = unicodedata.normalize("NFKD", value)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.lower().strip()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _value(values: list[str], mapping: dict[str, int], key: str) -> str:
    return _text(values[mapping[key]])


def _parse_date(value: str) -> date:
    text = _text(value)
    match = re.search(r"\d{2}/\d{2}/\d{4}", text)
    if match:
        text = match.group(0)
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValidationError(f"vencimento inválido: {text!r}")


def _parse_int(value: str, field: str) -> int:
    match = re.search(r"\d+", _text(value))
    if not match:
        raise ValidationError(f"{field} inválido")
    number = int(match.group(0))
    if number < 1:
        raise ValidationError(f"{field} deve ser >= 1")
    return number


def _parse_amount_cents(value: str) -> int:
    text = _text(value).replace("\xa0", " ").replace(" ", "")
    text = re.sub(r"(?i)r\$", "", text)
    if not text:
        raise ValidationError("valor da prestação vazio")
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") > 1:
        text = text.replace(".", "")
    elif text.count(".") == 1 and len(text.rsplit(".", 1)[1]) != 2:
        # Ponto como separador de milhar (ex.: 1.234).
        text = text.replace(".", "")
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError("valor da prestação inválido") from exc
    if amount < 0:
        raise ValidationError("valor da prestação negativo")
    cents = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if cents > 10_000_000_000:
        raise ValidationError("valor da prestação fora do limite")
    return cents


def _code(value: str) -> str:
    return re.sub(r"\s+", "", _text(value)) or "0"


def _numeric_code(value: str) -> str:
    code = _code(value)
    if code.isdigit():
        return str(int(code))
    return code


def _policy_number(company: str, branch: str, policy: str, item: str, endorsement: str) -> str:
    policy_code = _code(policy)
    if not policy_code:
        raise ValidationError("apólice vazia")
    return (
        f"{_code(company)}-{_code(branch)}/{policy_code}/"
        f"{_numeric_code(item)}/{_numeric_code(endorsement)}"
    )


def _is_hidden(table: Tag) -> bool:
    for element in (table, *table.parents):
        if not isinstance(element, Tag):
            continue
        style = _text(element.get("style")).lower().replace(" ", "")
        if "display:none" in style or "visibility:hidden" in style:
            return True
        if element.has_attr("hidden") or element.get("aria-hidden") == "true":
            return True
    return False


def _table_mapping(table: Tag) -> dict[str, int] | None:
    header_row = table.find("tr")
    if header_row is None:
        return None
    headers = header_row.find_all("th")
    if not headers:
        return None
    mapping: dict[str, int] = {}
    for index, header in enumerate(headers):
        if header.get("colspan") or header.get("rowspan"):
            return None
        canonical = _HEADER_MAP.get(_normalize(header.get_text(" ", strip=True)))
        if canonical and canonical not in mapping:
            mapping[canonical] = index
    if not _REQUIRED_HEADERS.issubset(mapping):
        return None
    return mapping


def _extract_producer(soup: BeautifulSoup) -> str:
    text = soup.get_text(" ", strip=True)
    match = re.search(
        r"c[oó]digo\s+do\s+corretor\s*:\s*([0-9]+)",
        text,
        flags=re.IGNORECASE,
    )
    return match.group(1) if match else ""


def _table_has_data(table: Tag) -> bool:
    return any(row.find("td") for row in table.find_all("tr"))


def _find_table(soup: BeautifulSoup) -> tuple[Tag, dict[str, int]] | None:
    candidates: list[tuple[Tag, dict[str, int], bool]] = []
    for table in soup.find_all("table"):
        mapping = _table_mapping(table)
        if mapping is None:
            continue
        candidates.append((table, mapping, _is_hidden(table)))
    if not candidates:
        return None
    with_data = [candidate for candidate in candidates if _table_has_data(candidate[0])]
    if with_data:
        visible = [candidate for candidate in with_data if not candidate[2]]
        table, mapping, _ = (visible or with_data)[0]
        return table, mapping
    visible = [candidate for candidate in candidates if not candidate[2]]
    table, mapping, _ = (visible or candidates)[0]
    return table, mapping


def parse_prestacoes_html(
    html: str | bytes,
    producer: str | None = None,
) -> list[RawInstallment]:
    """Converte o HTML de Prestações Pendentes em ``RawInstallment``.

    A tabela é localizada pelos cabeçalhos, nunca por posição. A segunda tabela
    (oculta, com layout reduzido) é ignorada quando existe uma versão visível.
    """
    soup = BeautifulSoup(html, "html.parser")
    found = _find_table(soup)
    if found is None:
        page_text = _normalize(soup.get_text(" ", strip=True))
        if any(_normalize(marker) in page_text for marker in _EMPTY_MARKERS):
            return []
        raise AdapterError("tabela de prestações pendentes não encontrada")

    table, mapping = found
    if producer is None:
        producer = _extract_producer(soup)

    items: list[RawInstallment] = []
    required_index = max(mapping.values())
    for row in table.find_all("tr"):
        cells = row.find_all("td", recursive=False)
        if not cells:
            continue
        if len(cells) <= required_index:
            raise ValidationError("linha de prestações pendentes incompleta")
        values = [cell.get_text(" ", strip=True) for cell in cells]
        if not any(values):
            continue

        company = _value(values, mapping, "company")
        branch = _value(values, mapping, "branch")
        policy = _value(values, mapping, "policy")
        item = _value(values, mapping, "item")
        endorsement = _value(values, mapping, "endorsement")
        insured = _value(values, mapping, "insured")
        installment_text = _value(values, mapping, "installment")
        amount_text = _value(values, mapping, "amount")
        due_date_text = _value(values, mapping, "due_date")

        if not insured:
            raise ValidationError("prestação sem segurado")
        installment_number = _parse_int(installment_text, "prestação")
        due_date = _parse_date(due_date_text)
        amount_cents = _parse_amount_cents(amount_text)
        policy_number = _policy_number(
            company,
            branch,
            policy,
            item,
            endorsement,
        )
        external_id = "|".join(
            (
                _code(company),
                _code(branch),
                _code(policy),
                _numeric_code(item),
                _numeric_code(endorsement),
                str(installment_number),
            )
        )
        items.append(
            RawInstallment(
                policy_number=policy_number,
                insured_name=" ".join(insured.split()),
                branch=f"Cia {_code(company)} / Ramo {_code(branch)}",
                installment_number=installment_number,
                due_date=due_date,
                amount_cents=amount_cents,
                producer=producer,
                external_id=external_id,
                kind=PendencyKind.PARCELA,
            )
        )
    return items


def format_query_date(value: date) -> str:
    return value.strftime("%d%m%Y")


def window_for(reference: date, days: int) -> FetchWindow:
    if days < 1:
        raise ValueError("dias da janela deve ser >= 1")
    return FetchWindow(start=reference - timedelta(days=days), end=reference)


__all__ = [
    "format_query_date",
    "parse_prestacoes_html",
    "window_for",
]
