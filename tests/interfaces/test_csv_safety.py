from __future__ import annotations

import pytest

from corretor.interfaces.web.csv_safety import neutralize_csv_formula


@pytest.mark.parametrize("value", ["=SOMA(1,1)", "+1+1", "-1+1", "@SUM(A1)", "\tcmd", "\rcmd"])
def test_prefixa_celulas_iniciadas_por_formula(value: str) -> None:
    assert neutralize_csv_formula(value) == "'" + value


@pytest.mark.parametrize("value", ["Cliente Fictício", "123", "", None, 10])
def test_preserva_celulas_normais(value) -> None:
    assert neutralize_csv_formula(value) == value
