"""Carregamento de `recipe.yaml` e extração genérica de HTML."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

import yaml
from bs4 import BeautifulSoup, Tag

from corretor.application.logic import (
    FieldSpec,
    Recipe,
    RecordsRecipe,
    TableRecipe,
    normalize_items,
    normalize_label,
    parse_recipe,
)
from corretor.domain.entities import RawInstallment
from corretor.domain.enums import PendencyKind
from corretor.domain.errors import AdapterError, PluginError, ValidationError

_SPACES = re.compile(r"\s+")


def load_recipe_file(path: Path) -> Recipe:
    try:
        loaded = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise PluginError(f"recipe.yaml inválido: {exc}") from exc
    if not isinstance(loaded, Mapping):
        raise PluginError("recipe.yaml deve ser um mapa")
    try:
        return parse_recipe(loaded)
    except PluginError as exc:
        raise PluginError(f"recipe.yaml inválido: {exc}") from exc


def _clean(value: str | None) -> str:
    return _SPACES.sub(" ", (value or "").replace("\xa0", " ")).strip()


def _element_value(element: Tag, attributes: tuple[str, ...]) -> str:
    if attributes:
        for attribute in attributes:
            raw = element.get(attribute)
            if raw is None:
                continue
            if isinstance(raw, list):
                raw = " ".join(str(item) for item in raw)
            value = _clean(str(raw))
            if value:
                return value
        return ""
    return _clean(element.get_text(" ", strip=True))


def _extract_value(scope: Tag, spec: FieldSpec) -> str:
    if not spec.selectors:
        return _element_value(scope, spec.attributes)
    for selector in spec.selectors:
        for element in scope.select(selector):
            if isinstance(element, Tag):
                value = _element_value(element, spec.attributes)
                if value:
                    return value
    return ""


def _parse_date(value: str, field: str) -> date:
    text = _clean(value)
    match = re.search(r"\d{2}/\d{2}/\d{4}", text)
    if match:
        text = match.group(0)
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValidationError(f"{field} inválido na receita")


def _parse_positive_int(value: str, field: str) -> int:
    match = re.search(r"\d+", _clean(value))
    if not match:
        raise ValidationError(f"{field} inválido na receita")
    number = int(match.group(0))
    if number < 1:
        raise ValidationError(f"{field} deve ser >= 1 na receita")
    return number


def _parse_amount_cents(value: str) -> int:
    text = _clean(value).replace(" ", "")
    text = re.sub(r"(?i)r\$", "", text)
    if not text:
        raise ValidationError("valor vazio na receita")
    negative = text.startswith("-")
    if negative:
        text = text[1:]
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") > 1 or text.count(".") == 1 and len(text.rsplit(".", 1)[1]) != 2:
        text = text.replace(".", "")
    try:
        amount = Decimal(text) * 100
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError("valor inválido na receita") from exc
    cents = int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if amount != cents:
        raise ValidationError("valor com mais de duas casas na receita")
    if negative:
        raise ValidationError("valor negativo na receita")
    if cents > 10_000_000_000:
        raise ValidationError("valor fora do limite na receita")
    return cents


def _build_item(values: Mapping[str, str], kind: PendencyKind) -> RawInstallment:
    def value(field: str) -> str:
        return _clean(values.get(field, ""))

    policy_number = value("policy_number")
    if not policy_number:
        raise ValidationError("apólice vazia na receita")
    insured_name = value("insured_name")
    if not insured_name:
        raise ValidationError("segurado vazio na receita")
    installment_number = _parse_positive_int(value("installment_number"), "parcela")
    due_date = _parse_date(value("due_date"), "vencimento")
    amount_cents = _parse_amount_cents(value("amount_cents"))
    deadline = _parse_date(value("deadline"), "data limite") if value("deadline") else None
    return RawInstallment(
        policy_number=policy_number,
        insured_name=insured_name,
        branch=value("branch"),
        installment_number=installment_number,
        due_date=due_date,
        amount_cents=amount_cents,
        producer=value("producer"),
        boleto_url=value("boleto_url"),
        boleto_code=value("boleto_code"),
        external_id=value("external_id"),
        deadline=deadline,
        alerts=value("alerts"),
        payment_method=value("payment_method"),
        adjusted_vigency=value("adjusted_vigency"),
        insurer_status=value("insurer_status"),
        kind=kind,
    )


def _find_table(soup: BeautifulSoup, selectors: tuple[str, ...]) -> Tag:
    for selector in selectors:
        for candidate in soup.select(selector):
            if not isinstance(candidate, Tag):
                continue
            if candidate.name == "table":
                return candidate
            nested = candidate.find("table")
            if isinstance(nested, Tag):
                return nested
    raise AdapterError("tabela da receita não encontrada")


def _table_rows(table: Tag) -> list[Tag]:
    return [
        row
        for row in table.find_all("tr")
        if isinstance(row, Tag) and row.find_parent("table") is table
    ]


def _row_cells(row: Tag) -> list[Tag]:
    return [cell for cell in row.find_all(["th", "td"], recursive=False) if isinstance(cell, Tag)]


def _extract_table(
    recipe: TableRecipe,
    soup: BeautifulSoup,
    kind: PendencyKind,
) -> list[RawInstallment]:
    table = _find_table(soup, recipe.selectors)
    rows = _table_rows(table)
    if not rows:
        raise AdapterError("tabela da receita sem cabeçalho")

    header_index = next(
        (
            index
            for index, row in enumerate(rows)
            if any(cell.name == "th" for cell in _row_cells(row))
        ),
        0,
    )
    header_cells = _row_cells(rows[header_index])
    if not header_cells:
        raise AdapterError("cabeçalho da tabela da receita vazio")
    headers = [normalize_label(cell.get_text(" ", strip=True)) for cell in header_cells]
    header_lookup: dict[str, int] = {}
    for index, header in enumerate(headers):
        if not header:
            continue
        if header in header_lookup:
            raise AdapterError(f"cabeçalho duplicado na receita: {header}")
        header_lookup[header] = index

    mapped: list[tuple[FieldSpec, int | None]] = []
    missing: list[str] = []
    for spec in recipe.columns:
        index = next(
            (header_lookup[header] for header in spec.headers if header in header_lookup),
            None,
        )
        if index is None and spec.required:
            missing.append(spec.field)
        mapped.append((spec, index))
    if missing:
        raise AdapterError(
            "coluna(s) obrigatória(s) ausente(s) na receita: " + ", ".join(sorted(missing))
        )

    items: list[RawInstallment] = []
    for row in rows[header_index + 1 :]:
        cells = _row_cells(row)
        if not cells or not any(_clean(cell.get_text(" ", strip=True)) for cell in cells):
            continue
        if len(cells) != len(header_cells):
            raise AdapterError("linha da receita com quantidade de colunas diferente do cabeçalho")
        values: dict[str, str] = {}
        for spec, index in mapped:
            if index is None:
                values[spec.field] = ""
                continue
            value = _extract_value(cells[index], spec)
            if spec.required and not value:
                raise AdapterError(f"campo obrigatório vazio na receita: {spec.field}")
            values[spec.field] = value
        items.append(_build_item(values, kind))
    return items


def _has_empty_text(soup: BeautifulSoup, phrases: tuple[str, ...]) -> bool:
    if not phrases:
        return False
    page_text = normalize_label(soup.get_text(" ", strip=True))
    return any(normalize_label(phrase) in page_text for phrase in phrases)


def _extract_records(
    recipe: RecordsRecipe,
    soup: BeautifulSoup,
    kind: PendencyKind,
) -> list[RawInstallment]:
    records: list[Tag] = []
    for selector in recipe.selectors:
        found = [element for element in soup.select(selector) if isinstance(element, Tag)]
        if found:
            records = found
            break
    if not records:
        if _has_empty_text(soup, recipe.empty_text):
            return []
        raise AdapterError("nenhum registro encontrado na receita; layout pode ter mudado")

    items: list[RawInstallment] = []
    for record in records:
        values: dict[str, str] = {}
        for spec in recipe.fields:
            value = _extract_value(record, spec)
            if spec.required and not value:
                raise AdapterError(f"campo obrigatório ausente na receita: {spec.field}")
            values[spec.field] = value
        items.append(_build_item(values, kind))
    return items


def extract_recipe_items(recipe: Recipe, html: str) -> list[RawInstallment]:
    if not html or not html.strip():
        raise AdapterError("HTML vazio na coleta por receita")
    soup = BeautifulSoup(html, "html.parser")
    if recipe.table is not None:
        items = _extract_table(recipe.table, soup, recipe.kind)
    elif recipe.records is not None:
        items = _extract_records(recipe.records, soup, recipe.kind)
    else:
        raise AdapterError("receita sem estratégia de extração")
    return normalize_items(items)
