from __future__ import annotations

import re
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from jinja2 import Environment

from corretor.application.logic import redact_urls, sanitize_url

from .text import plural

SAO_PAULO = ZoneInfo("America/Sao_Paulo")


def brl(cents: int | None) -> str:
    value = (cents or 0) / 100
    formatted = f"{value:,.2f}"
    return "R$ " + formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def datebr(value: date | datetime | None) -> str:
    if value is None:
        return "—"
    return value.strftime("%d/%m/%Y")


def datetimebr(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(SAO_PAULO).strftime("%d/%m/%Y %H:%M")


def short(value: str | None, length: int = 90) -> str:
    text = (value or "").strip()
    if len(text) <= length:
        return text
    return text[: length - 1] + "…"


def safe_url(value: str | None) -> str:
    return sanitize_url(value)


def pluralize(count: int, singular: str, plural_form: str | None = None) -> str:
    return plural(count, singular, plural_form)


def mask_cpf(value: str | None) -> str:
    """Mascara CPF para exibição: 123.***.***-01."""
    digits = re.sub(r"\D", "", value or "")
    if not digits:
        return ""
    if len(digits) != 11:
        return "***"
    return f"{digits[:3]}.***.***-{digits[-2:]}"


def register_filters(env: Environment) -> None:
    env.filters["brl"] = brl
    env.filters["datebr"] = datebr
    env.filters["datetimebr"] = datetimebr
    env.filters["short"] = short
    env.filters["safe_url"] = safe_url
    env.filters["redact_urls"] = redact_urls
    env.filters["pluralize"] = pluralize
    env.filters["mask_cpf"] = mask_cpf
