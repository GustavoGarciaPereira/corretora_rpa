from __future__ import annotations

from corretor.application.logic import redact_url, redact_urls


def test_redact_url_mascara_parametros_sensiveis() -> None:
    url = "https://portal.example/path?token=segredo123&id=42&session=abc&code=999&access_token=xyz"

    result = redact_url(url)

    for secret in ("segredo123", "abc", "999", "xyz"):
        assert secret not in result
    assert "id=42" in result
    assert "token=" in result
    assert "redacted" in result.lower()


def test_redact_url_preserva_url_sem_query() -> None:
    url = "https://portal.example/path/limpo"

    assert redact_url(url) == url


def test_redact_url_mascara_senha_embutida() -> None:
    result = redact_url("https://usuario:senhaSuperSecreta@portal.example/app")

    assert "senhaSuperSecreta" not in result
    assert "usuario" in result
    assert "redacted" in result.lower()


def test_redact_urls_substitui_multiplas_urls_e_preserva_pontuacao() -> None:
    text = "falha em https://a.example/x?token=um, e depois https://b.example/y?session=dois."

    result = redact_urls(text)

    assert "um" not in result
    assert "dois" not in result
    assert "https://a.example/x?" in result
    assert result.endswith(".")


def test_redact_urls_texto_vazio_ou_sem_url() -> None:
    assert redact_urls("") == ""
    assert redact_urls(None) == ""
    assert redact_urls("erro sem link") == "erro sem link"
