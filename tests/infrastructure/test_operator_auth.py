from __future__ import annotations

import json

import pytest
from pydantic import SecretStr

from corretor.application.logic.auth import hash_password, verify_password
from corretor.infrastructure.config import Settings
from corretor.infrastructure.credentials import CredentialsError
from corretor.infrastructure.operator_auth import (
    clear_operator_credentials,
    generate_operator_credentials,
    resolve_operator_credentials,
    store_operator_credentials,
)

PASSWORD = "senha-de-teste-longa"
SECRET = "segredo-de-sessao-de-teste-com-mais-de-32-caracteres"


class _FakeKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, value: str) -> None:
        self.data[(service, username)] = value

    def get_password(self, service: str, username: str) -> str | None:
        return self.data.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        del self.data[(service, username)]


def _env_settings(**updates) -> Settings:
    values = {
        "auth_credential_source": "env",
        "auth_username": "operador",
        "auth_password_hash": SecretStr(hash_password(PASSWORD)),
        "auth_session_secret": SecretStr(SECRET),
    }
    values.update(updates)
    return Settings(_env_file=None, **values)


def test_resolve_credenciais_por_env() -> None:
    settings = _env_settings()

    credentials = resolve_operator_credentials(settings)

    assert credentials.username == "operador"
    assert verify_password(PASSWORD, credentials.password_hash)
    assert credentials.session_secret == SECRET
    assert "password_hash" not in repr(credentials)
    assert "session_secret" not in repr(credentials)


def test_env_sem_hash_ou_segredo_falha() -> None:
    with pytest.raises(CredentialsError):
        resolve_operator_credentials(
            Settings(_env_file=None, auth_password_hash=None, auth_session_secret=SecretStr(SECRET))
        )
    with pytest.raises(CredentialsError):
        resolve_operator_credentials(
            Settings(
                _env_file=None,
                auth_password_hash=SecretStr(hash_password(PASSWORD)),
                auth_session_secret=SecretStr("curto"),
            )
        )


def test_generate_exige_senha_forte() -> None:
    with pytest.raises(CredentialsError):
        generate_operator_credentials(Settings(_env_file=None), "curta")


def test_store_resolve_e_clear_no_keyring(monkeypatch) -> None:
    fake = _FakeKeyring()
    monkeypatch.setattr("corretor.infrastructure.operator_auth._keyring", lambda: fake)
    settings = Settings(
        _env_file=None,
        auth_credential_source="keyring",
        auth_username="operador",
    )

    stored = store_operator_credentials(settings, PASSWORD, "operador")
    raw = json.loads(fake.data[("corretor-rpa", "operator-panel")])

    assert raw["username"] == "operador"
    assert verify_password(PASSWORD, raw["password_hash"])
    assert stored.session_secret == raw["session_secret"]
    resolved = resolve_operator_credentials(settings)
    assert resolved.username == "operador"
    assert resolved.password_hash == stored.password_hash

    clear_operator_credentials(settings)
    with pytest.raises(CredentialsError):
        resolve_operator_credentials(settings)


def test_source_invalido_falha() -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, auth_credential_source="arquivo")
