from __future__ import annotations

import pytest

from corretor.interfaces.web.csv_safety import neutralize_csv_formula


@pytest.mark.parametrize(
    "value",
    [
        "=SOMA(1,1)",
        "+1+1",
        "-1+1",
        "@SUM(A1)",
        "\tcmd",
        "\rcmd",
        "\ncmd",
        " =SOMA(1,1)",
        "   +1+1",
        "\t@SUM(A1)",
        "\n=1+1",
        "\r-1",
    ],
)
def test_prefixa_celulas_iniciadas_por_formula(value: str) -> None:
    assert neutralize_csv_formula(value) == "'" + value


@pytest.mark.parametrize("value", ["Cliente Fictício", " Cliente", "123", "", None, 10])
def test_preserva_celulas_normais(value) -> None:
    assert neutralize_csv_formula(value) == value
