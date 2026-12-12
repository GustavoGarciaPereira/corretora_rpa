from __future__ import annotations

import pytest
from pydantic import SecretStr

from corretor.infrastructure.config import Settings
from corretor.infrastructure.credentials import (
    CredentialsError,
    credentials_available,
    credentials_available_allianz,
    resolve_allianz_credentials,
    resolve_bradesco_credentials,
)


def test_resolve_credenciais_por_env_separa_cnpj_e_cpf() -> None:
    settings = Settings(
        bradesco_credential_source="env",
        bradesco_login="11222333000181",
        bradesco_login_user="12345678901",
        bradesco_login_password=SecretStr("segredo"),
    )
    credentials = resolve_bradesco_credentials(settings)
    assert credentials.login == "11222333000181"
    assert credentials.user == "12345678901"
    assert credentials.password == "segredo"
    assert credentials_available(settings) is True


def test_login_user_e_fallback_quando_login_vazio() -> None:
    settings = Settings(
        bradesco_credential_source="env",
        bradesco_login="",
        bradesco_login_user="12345678901",
        bradesco_login_password=SecretStr("segredo"),
    )
    credentials = resolve_bradesco_credentials(settings)
    assert credentials.login == "12345678901"
    assert credentials.user == "12345678901"


def test_env_incompleto_falha() -> None:
    settings = Settings(
        bradesco_credential_source="env",
        bradesco_login="",
        bradesco_login_user="",
        bradesco_login_password=None,
    )
    with pytest.raises(CredentialsError):
        resolve_bradesco_credentials(settings)
    assert credentials_available(settings) is False


def test_resolve_credenciais_allianz_por_env() -> None:
    settings = Settings(
        allianz_credential_source="env",
        allianz_login="corretor.teste",
        allianz_login_password=SecretStr("segredo"),
    )
    credentials = resolve_allianz_credentials(settings)
    assert credentials.login == "corretor.teste"
    assert credentials.user == "corretor.teste"
    assert credentials.password == "segredo"
    assert credentials_available_allianz(settings) is True


def test_allianz_env_incompleto_falha() -> None:
    settings = Settings(
        allianz_credential_source="env",
        allianz_login="",
        allianz_login_password=None,
    )
    with pytest.raises(CredentialsError):
        resolve_allianz_credentials(settings)
    assert credentials_available_allianz(settings) is False
