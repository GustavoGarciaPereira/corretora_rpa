"""Validação pura de receitas declarativas (`recipe.yaml`).

A receita descreve como extrair parcelas de uma página HTML usando seletores
semânticos com fallback e mapeamento de colunas por cabeçalho. Este módulo não
faz IO: valida o dicionário já carregado e devolve um modelo imutável para o
executor genérico.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass

from corretor.domain.enums import PendencyKind
from corretor.domain.errors import PluginError

RECIPE_VERSION = 1

REQUIRED_FIELDS: frozenset[str] = frozenset(
    {
        "policy_number",
        "insured_name",
        "branch",
        "installment_number",
        "due_date",
        "amount_cents",
    }
)
OPTIONAL_FIELDS: frozenset[str] = frozenset(
    {
        "producer",
        "boleto_url",
        "boleto_code",
        "external_id",
        "deadline",
        "alerts",
        "payment_method",
        "adjusted_vigency",
        "insurer_status",
    }
)
ALLOWED_FIELDS: frozenset[str] = REQUIRED_FIELDS | OPTIONAL_FIELDS

_FORBIDDEN_SELECTOR = re.compile(
    r"(?i)(?::nth-child|:nth-of-type|:first-child|:last-child|:eq\(|:nth\(|"
    r"_ngcontent-|_nghost-|ng-reflect-)"
)
_ATTRIBUTE_NAME = re.compile(r"^[a-zA-Z_:][-a-zA-Z0-9_:.]*$")
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class SourceSpec:
    url: str = ""
    url_config: str = ""
    state_path_config: str = ""
    headless: bool = True
    headless_config: str = ""
    timeout_ms: int = 60_000
    wait_for: tuple[str, ...] = ()
    session_expired_selectors: tuple[str, ...] = ()
    login_url_contains: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FieldSpec:
    field: str
    headers: tuple[str, ...] = ()
    selectors: tuple[str, ...] = ()
    attributes: tuple[str, ...] = ()
    required: bool = True


@dataclass(frozen=True, slots=True)
class TableRecipe:
    selectors: tuple[str, ...]
    columns: tuple[FieldSpec, ...]
    empty_text: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RecordsRecipe:
    selectors: tuple[str, ...]
    fields: tuple[FieldSpec, ...]
    empty_text: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Recipe:
    version: int
    kind: PendencyKind
    table: TableRecipe | None = None
    records: RecordsRecipe | None = None
    source: SourceSpec | None = None


def normalize_label(value: str) -> str:
    text = unicodedata.normalize("NFKD", value)
    text = "".join(char for char in text if not unicodedata.combining(char))
    return _SPACES.sub(" ", text).strip().lower()


def _mapping(value: object, context: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise PluginError(f"{context} deve ser um mapa")
    return value


def _unknown_keys(
    data: Mapping[str, object],
    allowed: set[str] | frozenset[str],
    context: str,
) -> None:
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        raise PluginError(f"{context}: chave(s) desconhecida(s): {', '.join(unknown)}")


def _non_empty_string(value: object, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PluginError(f"{context} deve ser texto não vazio")
    return value.strip()


def _string_list(value: object, context: str, *, required: bool = True) -> tuple[str, ...]:
    if value is None:
        if required:
            raise PluginError(f"{context} é obrigatório")
        return ()
    if not isinstance(value, (list, tuple)):
        raise PluginError(f"{context} deve ser uma lista")
    items = tuple(
        _non_empty_string(item, f"{context}[{index}]") for index, item in enumerate(value)
    )
    if required and not items:
        raise PluginError(f"{context} não pode ser vazio")
    return items


def validate_selector(selector: object, *, context: str) -> str:
    text = _non_empty_string(selector, context)
    if text.startswith("/") or text.startswith("("):
        raise PluginError(f"{context}: XPath/seletor posicional proibido: {text!r}")
    if _FORBIDDEN_SELECTOR.search(text):
        raise PluginError(f"{context}: seletor posicional/frágil proibido: {text!r}")
    return text


def _selector_list(value: object, context: str, *, required: bool = True) -> tuple[str, ...]:
    selectors = _string_list(value, context, required=required)
    return tuple(
        validate_selector(selector, context=f"{context}[{index}]")
        for index, selector in enumerate(selectors)
    )


def _attribute_list(value: object, context: str) -> tuple[str, ...]:
    attributes = _string_list(value, context, required=False)
    for index, attribute in enumerate(attributes):
        if not _ATTRIBUTE_NAME.fullmatch(attribute):
            raise PluginError(f"{context}[{index}] inválido: {attribute!r}")
    return attributes


def _parse_source(value: object) -> SourceSpec | None:
    if value is None:
        return None
    data = _mapping(value, "source")
    _unknown_keys(
        data,
        {
            "url",
            "url_config",
            "state_path_config",
            "headless",
            "headless_config",
            "timeout_ms",
            "wait_for",
            "session_expired_selectors",
            "login_url_contains",
        },
        "source",
    )
    url = data.get("url") or ""
    if not isinstance(url, str):
        raise PluginError("source.url deve ser texto")
    url_config = data.get("url_config") or ""
    state_path_config = data.get("state_path_config") or ""
    headless_config = data.get("headless_config") or ""
    for key, item in (
        ("url_config", url_config),
        ("state_path_config", state_path_config),
        ("headless_config", headless_config),
    ):
        if not isinstance(item, str):
            raise PluginError(f"source.{key} deve ser texto")
    headless = data.get("headless", True)
    if not isinstance(headless, bool):
        raise PluginError("source.headless deve ser booleano")
    timeout_ms = data.get("timeout_ms", 60_000)
    if not isinstance(timeout_ms, int) or isinstance(timeout_ms, bool) or timeout_ms < 1_000:
        raise PluginError("source.timeout_ms deve ser inteiro >= 1000")
    wait_for = _selector_list(data.get("wait_for"), "source.wait_for", required=False)
    session_expired = _selector_list(
        data.get("session_expired_selectors"),
        "source.session_expired_selectors",
        required=False,
    )
    login_urls = _string_list(
        data.get("login_url_contains"),
        "source.login_url_contains",
        required=False,
    )
    return SourceSpec(
        url=url.strip(),
        url_config=url_config.strip(),
        state_path_config=state_path_config.strip(),
        headless=headless,
        headless_config=headless_config.strip(),
        timeout_ms=timeout_ms,
        wait_for=wait_for,
        session_expired_selectors=session_expired,
        login_url_contains=login_urls,
    )


def _parse_field(
    field: str,
    value: object,
    *,
    mode: str,
) -> FieldSpec:
    if field not in ALLOWED_FIELDS:
        raise PluginError(f"{mode}: campo desconhecido: {field}")
    data = _mapping(value, f"{mode}.{field}")
    allowed = {"selectors", "attributes", "required"}
    if mode == "table":
        allowed.add("headers")
    _unknown_keys(data, allowed, f"{mode}.{field}")
    required = data.get("required", field in REQUIRED_FIELDS)
    if not isinstance(required, bool):
        raise PluginError(f"{mode}.{field}.required deve ser booleano")
    if field in REQUIRED_FIELDS and not required:
        raise PluginError(f"{mode}.{field}: campo obrigatório não pode ser opcional")
    headers: tuple[str, ...] = ()
    selectors: tuple[str, ...] = ()
    if mode == "table":
        raw_headers = _string_list(data.get("headers"), f"table.{field}.headers")
        headers = tuple(normalize_label(header) for header in raw_headers)
        selectors = _selector_list(
            data.get("selectors"), f"table.{field}.selectors", required=False
        )
    else:
        selectors = _selector_list(data.get("selectors"), f"records.{field}.selectors")
    attributes = _attribute_list(data.get("attributes"), f"{mode}.{field}.attributes")
    return FieldSpec(
        field=field,
        headers=headers,
        selectors=selectors,
        attributes=attributes,
        required=required,
    )


def _parse_fields(
    value: object,
    *,
    mode: str,
) -> tuple[FieldSpec, ...]:
    data = _mapping(value, f"{mode}.{'columns' if mode == 'table' else 'fields'}")
    if not data:
        raise PluginError(f"{mode}: nenhum campo configurado")
    fields = tuple(
        _parse_field(str(field), spec, mode=mode) for field, spec in sorted(data.items())
    )
    configured = {spec.field for spec in fields}
    missing = sorted(REQUIRED_FIELDS - configured)
    if missing:
        raise PluginError(f"{mode}: campo(s) obrigatório(s) ausente(s): {', '.join(missing)}")
    return fields


def _parse_table(value: object) -> TableRecipe:
    data = _mapping(value, "table")
    _unknown_keys(data, {"selectors", "columns", "empty_text"}, "table")
    return TableRecipe(
        selectors=_selector_list(data.get("selectors"), "table.selectors"),
        columns=_parse_fields(data.get("columns"), mode="table"),
        empty_text=_string_list(data.get("empty_text"), "table.empty_text", required=False),
    )


def _parse_records(value: object) -> RecordsRecipe:
    data = _mapping(value, "records")
    _unknown_keys(data, {"selectors", "fields", "empty_text"}, "records")
    return RecordsRecipe(
        selectors=_selector_list(data.get("selectors"), "records.selectors"),
        fields=_parse_fields(data.get("fields"), mode="records"),
        empty_text=_string_list(data.get("empty_text"), "records.empty_text", required=False),
    )


def parse_recipe(data: Mapping[str, object]) -> Recipe:
    payload = _mapping(data, "recipe")
    _unknown_keys(payload, {"version", "kind", "source", "table", "records"}, "recipe")
    version = payload.get("version")
    if version != RECIPE_VERSION:
        raise PluginError(f"versão de receita não suportada: {version!r}")
    raw_kind = payload.get("kind", PendencyKind.PARCELA.value)
    if not isinstance(raw_kind, str):
        raise PluginError("kind deve ser texto")
    try:
        kind = PendencyKind(raw_kind.upper())
    except ValueError as exc:
        raise PluginError(f"kind inválido: {raw_kind!r}") from exc

    has_table = payload.get("table") is not None
    has_records = payload.get("records") is not None
    if has_table == has_records:
        raise PluginError("a receita deve definir exatamente uma estratégia: table ou records")

    return Recipe(
        version=RECIPE_VERSION,
        kind=kind,
        table=_parse_table(payload["table"]) if has_table else None,
        records=_parse_records(payload["records"]) if has_records else None,
        source=_parse_source(payload.get("source")),
    )
