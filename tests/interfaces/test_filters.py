from __future__ import annotations

from jinja2 import Environment

from corretor.interfaces.web.filters import mask_cpf, register_filters


def test_mask_cpf_esconde_miolo() -> None:
    assert mask_cpf("123.456.789-01") == "123.***.***-01"
    assert mask_cpf("12345678901") == "123.***.***-01"


def test_mask_cpf_nao_expoe_valor_invalido() -> None:
    assert mask_cpf(None) == ""
    assert mask_cpf("") == ""
    assert mask_cpf("123") == "***"


def test_filtro_esta_registrado_no_jinja() -> None:
    env = Environment(autoescape=True)
    register_filters(env)

    rendered = env.from_string("{{ cpf|mask_cpf }}").render(cpf="123.456.789-01")

    assert rendered == "123.***.***-01"
