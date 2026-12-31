from __future__ import annotations

import json
import secrets
from dataclasses import dataclass, field

from pydantic import SecretStr

from corretor.application.logic.auth import (
    check_operator_password_strength,
    hash_password,
    is_valid_password_hash,
)

from .config import Settings
from .credentials import CredentialsError

MIN_SESSION_SECRET_LENGTH = 32


@dataclass(frozen=True)
class OperatorCredentials:
    username: str
    password_hash: str = field(repr=False)
    session_secret: str = field(repr=False)


def _secret_value(value: object) -> str:
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    return str(value or "")


def _keyring():
    try:
        import keyring
    except ImportError as exc:
        raise CredentialsError(
            "keyring não instalado; instale o extra 'vault' ou use AUTH_CREDENTIAL_SOURCE=env"
        ) from exc
    return keyring


def _validate_credentials(
    username: str, password_hash: str, session_secret: str
) -> OperatorCredentials:
    username = username.strip()
    if not username:
        raise CredentialsError("usuário de login do painel não configurado (AUTH_USERNAME)")
    if not is_valid_password_hash(password_hash):
        raise CredentialsError(
            "hash de senha do painel ausente ou inválido; gere com `corretor auth generate-env` "
            "ou `corretor auth set-password`"
        )
    if len(session_secret) < MIN_SESSION_SECRET_LENGTH:
        raise CredentialsError(
            "segredo de sessão do painel ausente ou curto (mínimo "
            f"{MIN_SESSION_SECRET_LENGTH} caracteres); gere com `corretor auth generate-env` "
            "ou `corretor auth set-password`"
        )
    return OperatorCredentials(
        username=username,
        password_hash=password_hash,
        session_secret=session_secret,
    )


def resolve_operator_credentials(settings: Settings) -> OperatorCredentials:
    if settings.auth_credential_source == "env":
        return _validate_credentials(
            settings.auth_username,
            _secret_value(settings.auth_password_hash).strip(),
            _secret_value(settings.auth_session_secret).strip(),
        )
    keyring = _keyring()
    try:
        raw = keyring.get_password(
            settings.auth_keyring_service,
            settings.auth_keyring_username,
        )
    except Exception as exc:  # noqa: BLE001 - backend do keyring indisponível
        raise CredentialsError(
            "falha ao acessar o keyring; verifique o backend do sistema"
        ) from exc
    if not raw:
        raise CredentialsError(
            "credenciais do operador não cadastradas no keyring; rode `corretor auth set-password`"
        )
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise CredentialsError("credenciais do operador inválidas no keyring") from exc
    if not isinstance(data, dict):
        raise CredentialsError("credenciais do operador inválidas no keyring")
    return _validate_credentials(
        str(data.get("username") or settings.auth_username),
        str(data.get("password_hash") or ""),
        str(data.get("session_secret") or ""),
    )


def generate_operator_credentials(
    settings: Settings, password: str, username: str | None = None
) -> OperatorCredentials:
    error = check_operator_password_strength(password)
    if error:
        raise CredentialsError(error)
    return _validate_credentials(
        (username or settings.auth_username).strip(),
        hash_password(password),
        secrets.token_urlsafe(48),
    )


def store_operator_credentials(
    settings: Settings, password: str, username: str | None = None
) -> OperatorCredentials:
    credentials = generate_operator_credentials(settings, password, username)
    _keyring().set_password(
        settings.auth_keyring_service,
        settings.auth_keyring_username,
        json.dumps(
            {
                "username": credentials.username,
                "password_hash": credentials.password_hash,
                "session_secret": credentials.session_secret,
            }
        ),
    )
    return credentials


def clear_operator_credentials(settings: Settings) -> None:
    try:
        _keyring().delete_password(
            settings.auth_keyring_service,
            settings.auth_keyring_username,
        )
    except Exception as exc:  # noqa: BLE001 - backend do keyring indisponível
        raise CredentialsError(f"não foi possível remover: {exc.__class__.__name__}") from exc


__all__ = [
    "MIN_SESSION_SECRET_LENGTH",
    "OperatorCredentials",
    "clear_operator_credentials",
    "generate_operator_credentials",
    "resolve_operator_credentials",
    "store_operator_credentials",
]
