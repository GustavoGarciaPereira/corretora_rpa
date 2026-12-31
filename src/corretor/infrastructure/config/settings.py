from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_base_dir() -> Path:
    checkout = Path(__file__).resolve().parents[4]
    if (checkout / "pyproject.toml").is_file() and (checkout / "src" / "corretor").is_dir():
        return checkout
    return Path.cwd().resolve()


BASE_DIR = Path(os.environ.get("CORRETOR_HOME", _default_base_dir())).expanduser().resolve()

SESSION_OVERRIDE_ATTRS = (
    "state_path",
    "login_url",
    "auto_login_enabled",
    "credential_source",
    "keyring_service",
    "keyring_username",
    "auto_login_timeout_s",
    "auto_login_manual_fallback_s",
    "auto_login_cooldown_s",
)


def _plugin_roots(plugin_paths: str) -> list[Path]:
    roots = [Path(__file__).resolve().parents[2] / "plugins"]
    if plugin_paths.strip():
        roots.extend(
            Path(part).expanduser() for part in plugin_paths.split(os.pathsep) if part.strip()
        )
    return roots


def allowed_plugin_keys(plugin_paths: str = "") -> set[str]:
    """Chaves de configuração declaradas pelos manifests dos plugins."""
    allowed: set[str] = set()
    for root in _plugin_roots(plugin_paths):
        if not root.exists():
            continue
        for child in root.iterdir():
            if not child.is_dir() or child.name.startswith("_"):
                continue
            manifest_path = child / "manifest.yaml"
            if not manifest_path.is_file():
                continue
            try:
                data = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                continue
            if not isinstance(data, dict):
                continue
            config = data.get("config") or {}
            if isinstance(config, dict):
                allowed.update(str(key) for key in config)
            slug = str(data.get("slug") or "").strip()
            if slug and data.get("session"):
                prefix = slug.replace("-", "_")
                allowed.update(f"{prefix}_{attr}" for attr in SESSION_OVERRIDE_ATTRS)
                allowed.update(
                    f"{prefix}_login", f"{prefix}_login_user", f"{prefix}_login_password"
                )
    return allowed


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="allow",
    )

    app_name: str = "Corretor RPA"
    environment: str = "production"
    panel_local_only: bool = True
    panel_allowed_hosts: str = "localhost,127.0.0.1,[::1]"
    log_level: str = "INFO"
    log_format: str = "json"  # json | text

    database_url: str = f"sqlite:///{BASE_DIR / 'data' / 'corretor.db'}"
    evidence_dir: Path = BASE_DIR / "data" / "evidence"
    discovery_dir: Path = BASE_DIR / "data" / "discovery"
    evidence_retention_days: int = Field(default=90, ge=1)
    screenshot_retention_days: int = Field(default=7, ge=1)
    data_retention_days: int = Field(default=365, ge=1)
    closed_pendency_retention_days: int = Field(default=730, ge=1)
    operator_name: str = "Operador local"

    auth_enabled: bool = False
    auth_username: str = "operador"
    auth_password_hash: SecretStr | None = None
    auth_session_secret: SecretStr | None = None
    auth_credential_source: str = "env"  # env | keyring
    auth_keyring_service: str = "corretor-rpa"
    auth_keyring_username: str = "operator-panel"
    auth_session_ttl_minutes: int = Field(default=480, ge=1, le=43200)
    auth_login_max_attempts: int = Field(default=5, ge=1, le=100)
    auth_login_lockout_seconds: int = Field(default=300, ge=1, le=86400)

    enable_scheduler: bool = False
    scheduler_hour: int = 8
    scheduler_minute: int = 0
    scheduler_days: str = "mon-fri"
    timezone: str = "America/Sao_Paulo"
    stale_after_hours: int = 26
    seed_demo: bool = False
    plugin_paths: str = ""
    background_collection_enabled: bool = True
    collection_timeout_s: int = Field(default=900, ge=1)
    snapshot_anomaly_min_items: int = Field(default=4, ge=1)
    snapshot_anomaly_drop_ratio: float = Field(default=0.5, gt=0, le=1)

    backup_dir: Path | None = None
    backup_retention_days: int = Field(default=30, ge=1)

    session_renewal_enabled: bool = True
    session_renewal_timeout_s: int = 600
    session_renewal_local_only: bool = True

    @field_validator("environment", mode="before")
    @classmethod
    def _validate_environment(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip().lower()
        if value not in {"development", "production"}:
            raise ValueError("ENVIRONMENT deve ser 'development' ou 'production'")
        return value

    @field_validator("auth_credential_source", mode="before")
    @classmethod
    def _validate_auth_source(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip().lower()
        if value not in {"env", "keyring"}:
            raise ValueError("AUTH_CREDENTIAL_SOURCE deve ser 'env' ou 'keyring'")
        return value

    @field_validator("auth_username", mode="before")
    @classmethod
    def _validate_auth_username(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
        if not value:
            raise ValueError("AUTH_USERNAME não pode ficar vazio")
        return value

    @model_validator(mode="after")
    def _validate_auth_requirements(self):
        if not self.panel_local_only and not self.auth_enabled:
            raise ValueError("PANEL_LOCAL_ONLY=false exige AUTH_ENABLED=true")
        return self

    @model_validator(mode="after")
    def _validate_plugin_extras(self):
        extras = self.model_extra or {}
        if not extras:
            return self
        allowed = allowed_plugin_keys(self.plugin_paths)
        unknown = sorted(key for key in extras if key not in allowed)
        if unknown:
            raise ValueError(
                "chaves de configuração desconhecidas (declare no manifest do plugin): "
                + ", ".join(unknown)
            )
        return self

    @property
    def backup_directory(self) -> Path:
        if self.backup_dir is not None:
            configured = Path(self.backup_dir).expanduser()
            return configured if configured.is_absolute() else BASE_DIR / configured
        prefix = "sqlite:///"
        if self.database_url.startswith(prefix):
            raw = self.database_url.removeprefix(prefix)
            if raw and raw != ":memory:":
                return Path(raw).expanduser().parent / "backups"
        return BASE_DIR / "data" / "backups"

    @property
    def plugin_path_list(self) -> list[Path]:
        if not self.plugin_paths.strip():
            return []
        return [
            Path(part).expanduser() for part in self.plugin_paths.split(os.pathsep) if part.strip()
        ]

    def plugin_value(self, key: str, default: object = None) -> object:
        """Lê uma chave de plugin do extra, ambiente ou default declarado."""
        if key in self.__pydantic_extra__:
            return self.__pydantic_extra__[key]
        env_key = key.upper()
        if env_key in os.environ:
            return os.environ[env_key]
        return default
