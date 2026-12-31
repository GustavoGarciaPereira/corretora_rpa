from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from corretor.application.logic.auth import (
    check_operator_password_strength,
    create_session_token,
    credential_version,
    hash_password,
    is_valid_password_hash,
    verify_operator_credentials,
    verify_password,
    verify_session_token,
)

PASSWORD = "senha-de-teste-longa"
SECRET = "segredo-de-sessao-de-teste-com-mais-de-32-caracteres"


def test_hash_de_senha_e_verificavel_e_usa_sal_aleatorio() -> None:
    first = hash_password(PASSWORD)
    second = hash_password(PASSWORD)

    assert first != second
    assert first.startswith("scrypt$")
    assert is_valid_password_hash(first)
    assert verify_password(PASSWORD, first)
    assert not verify_password("outra-senha", first)
    assert not verify_password("", first)


def test_hash_invalido_e_rejeitado() -> None:
    assert not is_valid_password_hash(None)
    assert not is_valid_password_hash("")
    assert not is_valid_password_hash("md5$abc")
    assert not verify_password(PASSWORD, "scrypt$1$2$3$abc$def")
    assert not verify_password(PASSWORD, "")


def test_senha_vazia_nao_gera_hash() -> None:
    with pytest.raises(ValueError):
        hash_password("")


def test_forca_de_senha_exige_minimo() -> None:
    assert check_operator_password_strength("curta") is not None
    assert check_operator_password_strength(PASSWORD) is None


def test_credenciais_do_operador_em_tempo_constante() -> None:
    encoded = hash_password(PASSWORD)

    assert verify_operator_credentials("operador", PASSWORD, "operador", encoded)
    assert not verify_operator_credentials("outro", PASSWORD, "operador", encoded)
    assert not verify_operator_credentials("operador", "senha-errada", "operador", encoded)
    assert not verify_operator_credentials("operador", PASSWORD, "", encoded)


def test_token_de_sessao_ida_e_volta() -> None:
    encoded = hash_password(PASSWORD)
    now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
    token = create_session_token("operador", encoded, SECRET, ttl_seconds=600, now=now)

    session = verify_session_token(
        token, SECRET, encoded, "operador", now=now + timedelta(seconds=10)
    )

    assert session is not None
    assert session.username == "operador"
    assert session.issued_at == int(now.timestamp())
    assert session.expires_at == int(now.timestamp()) + 600


def test_token_adulterado_ou_assinatura_errada_e_rejeitado() -> None:
    encoded = hash_password(PASSWORD)
    token = create_session_token("operador", encoded, SECRET, ttl_seconds=600)
    payload, signature = token.split(".", 1)
    tampered_payload = payload[:-1] + ("A" if payload[-1] != "A" else "B")

    assert (
        verify_session_token(f"{tampered_payload}.{signature}", SECRET, encoded, "operador") is None
    )
    assert verify_session_token(f"{payload}.{signature[:-1]}A", SECRET, encoded, "operador") is None
    assert verify_session_token(token, "outro-segredo", encoded, "operador") is None
    assert verify_session_token("sem-ponto", SECRET, encoded, "operador") is None
    assert verify_session_token("", SECRET, encoded, "operador") is None


def test_token_expirado_ou_usuario_diferente_e_rejeitado() -> None:
    encoded = hash_password(PASSWORD)
    now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
    token = create_session_token("operador", encoded, SECRET, ttl_seconds=60, now=now)

    assert (
        verify_session_token(token, SECRET, encoded, "operador", now=now + timedelta(seconds=60))
        is None
    )
    assert verify_session_token(token, SECRET, encoded, "outro", now=now) is None


def test_troca_de_senha_invalida_sessoes_antigas() -> None:
    old_hash = hash_password(PASSWORD)
    new_hash = hash_password(PASSWORD)
    now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
    token = create_session_token("operador", old_hash, SECRET, ttl_seconds=600, now=now)

    assert credential_version(old_hash) != credential_version(new_hash)
    assert verify_session_token(token, SECRET, old_hash, "operador", now=now) is not None
    assert verify_session_token(token, SECRET, new_hash, "operador", now=now) is None
