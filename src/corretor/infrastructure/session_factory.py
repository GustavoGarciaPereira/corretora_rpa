from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

import corretor.plugins
from corretor.domain.entities import AdapterManifest, SessionConfig

from .config import BASE_DIR, Settings
from .credentials import credentials_available, credentials_available_allianz


@dataclass(frozen=True, slots=True)
class RenewalProfile:
    slug: str
    name: str
    state_path: Path
    login_url: str
    renewal_script: str
    auto_login_script: str
    worker_markers: tuple[str, ...]
    manual_command: str
    manual_hint: str
    credential_provider: str
    credential_source: str
    credential_env_keys: tuple[str, ...]
    keyring_service: str
    keyring_username: str
    auto_login_enabled: bool
    auto_login_timeout_s: int
    auto_login_manual_fallback_s: int
    auto_login_cooldown_s: int
    renewal_timeout_s: int
    renewal_enabled: bool


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: object, default: int) -> int:
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except ValueError:
        return default


def _resolve_state_path(raw: object, fallback: str) -> Path:
    text = str(raw or fallback or "").strip()
    if not text:
        return BASE_DIR / "data" / "sessions" / "state.json"
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


def resolve_renewal_profile(settings: Settings, manifest: AdapterManifest) -> RenewalProfile:
    """Resolve a configuração declarada no manifest, com override por ambiente."""
    session = manifest.session or SessionConfig()
    prefix = manifest.slug.replace("-", "_")

    def pick(attr: str, default: object) -> object:
        setting_name = f"{prefix}_{attr}"
        if hasattr(settings, setting_name):
            value = getattr(settings, setting_name)
            if value is not None:
                return value
        env_name = f"{prefix.upper()}_{attr.upper()}"
        if env_name in os.environ:
            return os.environ[env_name]
        return default

    state_path = _resolve_state_path(
        pick("state_path", session.state_path),
        session.state_path or f"data/sessions/{manifest.slug}.json",
    )
    return RenewalProfile(
        slug=manifest.slug,
        name=manifest.name,
        state_path=state_path,
        login_url=str(pick("login_url", session.login_url) or ""),
        renewal_script=session.renewal_script,
        auto_login_script=session.auto_login_script,
        worker_markers=session.worker_markers,
        manual_command=session.manual_command,
        manual_hint=session.manual_hint,
        credential_provider=session.credential_provider,
        credential_source=str(pick("credential_source", session.credential_source)),
        credential_env_keys=session.credential_env_keys,
        keyring_service=str(pick("keyring_service", session.keyring_service)),
        keyring_username=str(pick("keyring_username", session.keyring_username)),
        auto_login_enabled=_as_bool(pick("auto_login_enabled", session.auto_login_enabled)),
        auto_login_timeout_s=_as_int(
            pick("auto_login_timeout_s", session.auto_login_timeout_s),
            session.auto_login_timeout_s,
        ),
        auto_login_manual_fallback_s=_as_int(
            pick("auto_login_manual_fallback_s", session.auto_login_manual_fallback_s),
            session.auto_login_manual_fallback_s,
        ),
        auto_login_cooldown_s=_as_int(
            pick("auto_login_cooldown_s", session.auto_login_cooldown_s),
            session.auto_login_cooldown_s,
        ),
        renewal_timeout_s=int(settings.session_renewal_timeout_s),
        renewal_enabled=bool(settings.session_renewal_enabled),
    )


def credentials_available_for_profile(profile: RenewalProfile, settings: Settings) -> bool:
    if profile.credential_provider == "bradesco":
        return credentials_available(settings)
    if profile.credential_provider == "allianz":
        return credentials_available_allianz(settings)
    if profile.credential_source == "env":
        return bool(profile.credential_env_keys) and all(
            bool(os.environ.get(key)) for key in profile.credential_env_keys
        )
    try:
        import keyring

        return bool(keyring.get_password(profile.keyring_service, profile.keyring_username))
    except Exception:  # noqa: BLE001 - sem keyring/backend = sem credenciais
        return False


def default_profile_for_slug(settings: Settings, slug: str) -> RenewalProfile:
    path = Path(corretor.plugins.__file__).resolve().parent / slug / "manifest.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    manifest = AdapterManifest(**data)
    return resolve_renewal_profile(settings, manifest)


def build_renewal_managers(
    settings: Settings,
    manifests: Sequence[AdapterManifest],
):
    from .renewal import SessionRenewalManager

    managers: dict[str, SessionRenewalManager] = {}
    for manifest in manifests:
        if manifest.session is None:
            continue
        profile = resolve_renewal_profile(settings, manifest)
        managers[manifest.slug] = SessionRenewalManager(settings, profile=profile)
    return managers
