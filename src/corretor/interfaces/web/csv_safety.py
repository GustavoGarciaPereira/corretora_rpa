from __future__ import annotations

from collections.abc import Iterable

FORMULA_PREFIXES = ("=", "+", "-", "@")
LEADING_CONTROL_PREFIXES = ("\t", "\r", "\n")
LEADING_WHITESPACE = " \t\r\n"


def neutralize_csv_formula(value: object) -> object:
    """Impede que uma célula exportada seja interpretada como fórmula.

    Considera também espaços/controles à esquerda (ex.: ``" =SOMA(1,1)"`` ou
    ``"\\n=1"``), que alguns leitores de planilha ignoram antes de avaliar.
    """
    if not isinstance(value, str) or not value:
        return value
    if value.startswith(LEADING_CONTROL_PREFIXES):
        return "'" + value
    if value.lstrip(LEADING_WHITESPACE).startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def neutralize_csv_row(values: Iterable[object]) -> list[object]:
    return [neutralize_csv_formula(value) for value in values]


__all__ = [
    "FORMULA_PREFIXES",
    "LEADING_CONTROL_PREFIXES",
    "LEADING_WHITESPACE",
    "neutralize_csv_formula",
    "neutralize_csv_row",
]
