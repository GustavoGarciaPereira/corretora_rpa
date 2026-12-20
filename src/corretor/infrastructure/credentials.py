from __future__ import annotations

import json
import os

from pydantic import SecretStr

from corretor.domain.entities import AdapterManifest

from .config import Settings
from .plugin_config import manifest_for_slug, resolve_plugin_value


class CredentialsError(RuntimeError):
    pass


class LoginCredentials:
    def __init__(self, login: str, user: str, password: str) -> None:
        self.login = login
        self.user = user
        self.password = password


def _secret_value(value: object) -> str:
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    return str(value or "")


def _plugin_manifest(settings: Settings, slug: str) -> AdapterManifest | None:
    return manifest_for_slug(settings, slug)


def _value(settings: Settings, slug: str, key: str, default: object = None) -> object:
    manifest = _plugin_manifest(settings, slug)
    if manifest is None:
        extra = settings.__pydantic_extra__ or {}
        if key in extra:
            return extra[key]
        if key.upper() in os.environ:
            return os.environ[key.upper()]
        return default
    return resolve_plugin_value(settings, manifest, key, default)


def _keyring():
    try:
        import keyring
    except ImportError as exc:
        raise CredentialsError("keyring não instalado; instale o extra 'vault'") from exc
    return keyring


def resolve_bradesco_credentials(settings: Settings) -> LoginCredentials:
    if str(_value(settings, "bradesco", "bradesco_credential_source", "keyring")) == "env":
        login = str(_value(settings, "bradesco", "bradesco_login", "")).strip()
        user = str(_value(settings, "bradesco", "bradesco_login_user", "")).strip()
        password = _secret_value(_value(settings, "bradesco", "bradesco_login_password", None))
        if not (login or user) or not password:
            raise CredentialsError(
                "BRADESCO_LOGIN/BRADESCO_LOGIN_USER e BRADESCO_LOGIN_PASSWORD não configurados"
            )
        return LoginCredentials(login=login or user, user=user or login, password=password)

    keyring = _keyring()
    service = str(_value(settings, "bradesco", "bradesco_keyring_service", "corretor-rpa"))
    username = str(_value(settings, "bradesco", "bradesco_keyring_username", "bradesco-login"))
    try:
        raw = keyring.get_password(service, username)
    except Exception as exc:  # noqa: BLE001
        raise CredentialsError(
            "falha ao acessar o keyring; verifique o backend do sistema"
        ) from exc
    if not raw:
        raise CredentialsError("credenciais do Bradesco não cadastradas no keyring")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise CredentialsError("credenciais inválidas no keyring") from exc
    login = str(data.get("login") or "").strip()
    user = str(data.get("user") or "").strip()
    password = str(data.get("password") or "")
    if not (login or user) or not password:
        raise CredentialsError("credenciais incompletas no keyring")
    return LoginCredentials(login=login or user, user=user or login, password=password)


def credentials_available(settings: Settings) -> bool:
    try:
        resolve_bradesco_credentials(settings)
        return True
    except CredentialsError:
        return False


def resolve_allianz_credentials(settings: Settings) -> LoginCredentials:
    if str(_value(settings, "allianz", "allianz_credential_source", "keyring")) == "env":
        login = str(_value(settings, "allianz", "allianz_login", "")).strip()
        password = _secret_value(_value(settings, "allianz", "allianz_login_password", None))
        if not login or not password:
            raise CredentialsError("ALLIANZ_LOGIN e ALLIANZ_LOGIN_PASSWORD não configurados")
        return LoginCredentials(login=login, user=login, password=password)

    keyring = _keyring()
    service = str(_value(settings, "allianz", "allianz_keyring_service", "corretor-rpa"))
    username = str(_value(settings, "allianz", "allianz_keyring_username", "allianz-login"))
    try:
        raw = keyring.get_password(service, username)
    except Exception as exc:  # noqa: BLE001
        raise CredentialsError(
            "falha ao acessar o keyring; verifique o backend do sistema"
        ) from exc
    if not raw:
        raise CredentialsError("credenciais da Allianz não cadastradas no keyring")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise CredentialsError("credenciais inválidas no keyring") from exc
    login = str(data.get("login") or data.get("user") or "").strip()
    password = str(data.get("password") or "")
    if not login or not password:
        raise CredentialsError("credenciais incompletas no keyring")
    return LoginCredentials(login=login, user=login, password=password)


def credentials_available_allianz(settings: Settings) -> bool:
    try:
        resolve_allianz_credentials(settings)
        return True
    except CredentialsError:
        return False


def store_bradesco_credentials(
    settings: Settings,
    login: str,
    user: str,
    password: str,
) -> None:
    if not (login.strip() or user.strip()) or not password:
        raise CredentialsError("CNPJ/CPF e senha são obrigatórios")
    keyring = _keyring()
    service = str(_value(settings, "bradesco", "bradesco_keyring_service", "corretor-rpa"))
    username = str(_value(settings, "bradesco", "bradesco_keyring_username", "bradesco-login"))
    keyring.set_password(
        service,
        username,
        json.dumps({"login": login.strip(), "user": user.strip(), "password": password}),
    )


def clear_bradesco_credentials(settings: Settings) -> None:
    keyring = _keyring()
    service = str(_value(settings, "bradesco", "bradesco_keyring_service", "corretor-rpa"))
    username = str(_value(settings, "bradesco", "bradesco_keyring_username", "bradesco-login"))
    try:
        keyring.delete_password(service, username)
    except Exception as exc:  # noqa: BLE001
        raise CredentialsError(f"não foi possível remover: {exc.__class__.__name__}") from exc


def resolve_credentials_for_profile(settings: Settings, profile) -> LoginCredentials:
    if profile.credential_provider == "bradesco":
        return resolve_bradesco_credentials(settings)
    if profile.credential_provider == "allianz":
        return resolve_allianz_credentials(settings)
    manifest = _plugin_manifest(settings, profile.slug)
    if profile.credential_source == "env":
        if manifest is None:
            raise CredentialsError("plugin não encontrado para resolver credenciais")
        login_key = profile.credential_env_keys[0].lower() if profile.credential_env_keys else ""
        password_key = (
            profile.credential_env_keys[-1].lower() if len(profile.credential_env_keys) > 1 else ""
        )
        login = str(resolve_plugin_value(settings, manifest, login_key, "")).strip()
        password = _secret_value(resolve_plugin_value(settings, manifest, password_key, None))
        if not login or not password:
            raise CredentialsError(f"credenciais de {profile.slug} não configuradas no ambiente")
        return LoginCredentials(login=login, user=login, password=password)
    keyring = _keyring()
    try:
        raw = keyring.get_password(profile.keyring_service, profile.keyring_username)
    except Exception as exc:  # noqa: BLE001
        raise CredentialsError(
            "falha ao acessar o keyring; verifique o backend do sistema"
        ) from exc
    if not raw:
        raise CredentialsError(f"credenciais de {profile.slug} não cadastradas no keyring")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise CredentialsError("credenciais inválidas no keyring") from exc
    login = str(data.get("login") or data.get("user") or "").strip()
    password = str(data.get("password") or "")
    if not login or not password:
        raise CredentialsError("credenciais incompletas no keyring")
    return LoginCredentials(login=login, user=login, password=password)


def store_credentials_for_profile(
    settings: Settings, profile, login: str, user: str, password: str
) -> None:
    if not (login.strip() or user.strip()) or not password:
        raise CredentialsError("login e senha são obrigatórios")
    keyring = _keyring()
    keyring.set_password(
        profile.keyring_service,
        profile.keyring_username,
        json.dumps({"login": login.strip(), "user": user.strip(), "password": password}),
    )


def clear_credentials_for_profile(settings: Settings, profile) -> None:
    keyring = _keyring()
    try:
        keyring.delete_password(profile.keyring_service, profile.keyring_username)
    except Exception as exc:  # noqa: BLE001
        raise CredentialsError(f"não foi possível remover: {exc.__class__.__name__}") from exc


__all__ = [
    "CredentialsError",
    "LoginCredentials",
    "clear_bradesco_credentials",
    "clear_credentials_for_profile",
    "credentials_available",
    "credentials_available_allianz",
    "resolve_allianz_credentials",
    "resolve_bradesco_credentials",
    "resolve_credentials_for_profile",
    "store_bradesco_credentials",
    "store_credentials_for_profile",
]
