from __future__ import annotations

from collections.abc import Iterable

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def neutralize_csv_formula(value: object) -> object:
    """Impede que uma célula exportada seja interpretada como fórmula."""
    if not isinstance(value, str) or not value:
        return value
    if value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def neutralize_csv_row(values: Iterable[object]) -> list[object]:
    return [neutralize_csv_formula(value) for value in values]


__all__ = ["FORMULA_PREFIXES", "neutralize_csv_formula", "neutralize_csv_row"]
