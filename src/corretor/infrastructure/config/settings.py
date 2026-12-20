from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_base_dir() -> Path:
    checkout = Path(__file__).resolve().parents[4]
    if (checkout / "pyproject.toml").is_file() and (checkout / "src" / "corretor").is_dir():
        return checkout
    return Path.cwd().resolve()


BASE_DIR = Path(os.environ.get("CORRETOR_HOME", _default_base_dir())).expanduser().resolve()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="forbid",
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

    bradesco_state_path: Path = BASE_DIR / "data" / "sessions" / "bradesco.json"
    bradesco_login_url: str = (
        "https://wwwn.bradescoseguros.com.br/pnegocios2/wps/portal/portaldenegociosnovo/"
    )
    session_renewal_enabled: bool = True
    session_renewal_timeout_s: int = 600
    session_renewal_local_only: bool = True

    bradesco_auto_login_enabled: bool = True
    bradesco_credential_source: str = "keyring"  # keyring | env
    bradesco_keyring_service: str = "corretor-rpa"
    bradesco_keyring_username: str = "bradesco-login"
    bradesco_login: str = ""
    bradesco_login_user: str = ""
    bradesco_login_password: SecretStr | None = None
    bradesco_auto_login_headless: bool = True
    bradesco_auto_login_timeout_s: int = 120
    bradesco_auto_login_manual_fallback_s: int = 0
    bradesco_auto_login_cooldown_s: int = 300
    bradesco_endpoint: str = (
        "https://wwwn.bradescoseguros.com.br/pnegocios/wps/"
        "PA_BSPN-DBoardAuto-PU/api/parcelas/v1/list"
    )
    bradesco_proposals_endpoint: str = (
        "https://wwwn.bradescoseguros.com.br/pnegocios/wps/"
        "PA_BSPN-DBoardAuto-PU/api/propostas/pendentes/v1/view"
    )
    bradesco_consulta_expressa_url: str = (
        "https://wwwn.bradescoseguros.com.br/pnegocios/wps/myportal/"
        "portalnegocios/arealogada/auto/servicos/consulta-expressa"
    )
    bradesco_collect_parcelas: bool = True
    bradesco_collect_proposals: bool = False
    bradesco_prestacoes_days: int = Field(default=90, ge=1, le=3650)
    bradesco_prestacoes_max_pages: int = Field(default=500, ge=1, le=5000)
    bradesco_headless: bool = True
    bradesco_timeout_ms: int = 60_000

    # API oficial (OAuth2 client credentials + mTLS opcional)
    bradesco_mode: str = "auto"  # auto | api | html
    bradesco_api_base_url: str = (
        "https://sauto.bradescoseguros.com.br/V2/WSBL-GerenciaCarteiraCsp/service"
    )
    bradesco_api_token_url: str = "https://sauto.bradescoseguros.com.br/V2/Auth"
    bradesco_api_client_id: str = ""
    bradesco_api_client_secret: SecretStr | None = None
    bradesco_api_secret_source: str = "env"  # env | keyring
    bradesco_api_keyring_service: str = "corretor-rpa"
    bradesco_api_keyring_username: str = "bradesco-api"
    bradesco_api_cnpj_provedor: str = ""
    bradesco_api_cpf_cnpj_corretor: str = ""
    bradesco_api_scope: str = "web"
    bradesco_api_feature_toggle: str = "0"
    bradesco_api_token_extra: str = ""
    bradesco_api_cert_path: Path | None = None
    bradesco_api_key_path: Path | None = None
    bradesco_api_ca_bundle: Path | None = None
    bradesco_api_verify_tls: bool = True
    bradesco_api_timeout_ms: int = 60_000

    allianz_state_path: Path = BASE_DIR / "data" / "sessions" / "allianz.json"
    allianz_legacy_url: str = "https://www.allianznet.com.br/drbl13/avencer/control.do"
    allianz_export_url: str = "https://www.allianznet.com.br/drbl13/GerarArquivoServlet"
    allianz_headless: bool = False
    allianz_timeout_ms: int = 60_000
    allianz_max_pages: int = Field(default=50, ge=1, le=500)

    allianz_login_url: str = "https://www.allianznet.com.br/ngx-azb-epac/public/home"
    allianz_credential_source: str = "keyring"  # keyring | env
    allianz_keyring_service: str = "corretor-rpa"
    allianz_keyring_username: str = "allianz-login"
    allianz_login: str = ""
    allianz_login_password: SecretStr | None = None
    allianz_auto_login_enabled: bool = False
    allianz_auto_login_headless: bool = True
    allianz_auto_login_timeout_s: int = 120
    allianz_auto_login_manual_fallback_s: int = 0
    allianz_auto_login_cooldown_s: int = 300

    @field_validator("environment", mode="before")
    @classmethod
    def _validate_environment(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip().lower()
        if value not in {"development", "production"}:
            raise ValueError("ENVIRONMENT deve ser 'development' ou 'production'")
        return value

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

    @property
    def bradesco_context(self) -> dict[str, object]:
        return {
            "bradesco_state_path": str(self.bradesco_state_path),
            "bradesco_endpoint": self.bradesco_endpoint,
            "bradesco_proposals_endpoint": self.bradesco_proposals_endpoint,
            "bradesco_consulta_expressa_url": self.bradesco_consulta_expressa_url,
            "bradesco_collect_parcelas": self.bradesco_collect_parcelas,
            "bradesco_collect_proposals": self.bradesco_collect_proposals,
            "bradesco_prestacoes_days": self.bradesco_prestacoes_days,
            "bradesco_prestacoes_max_pages": self.bradesco_prestacoes_max_pages,
            "bradesco_headless": self.bradesco_headless,
            "bradesco_timeout_ms": self.bradesco_timeout_ms,
            "bradesco_mode": self.bradesco_mode,
            "bradesco_api_base_url": self.bradesco_api_base_url,
            "bradesco_api_token_url": self.bradesco_api_token_url,
            "bradesco_api_client_id": self.bradesco_api_client_id,
            "bradesco_api_client_secret": self.bradesco_api_client_secret,
            "bradesco_api_secret_source": self.bradesco_api_secret_source,
            "bradesco_api_keyring_service": self.bradesco_api_keyring_service,
            "bradesco_api_keyring_username": self.bradesco_api_keyring_username,
            "bradesco_api_cnpj_provedor": self.bradesco_api_cnpj_provedor,
            "bradesco_api_cpf_cnpj_corretor": self.bradesco_api_cpf_cnpj_corretor,
            "bradesco_api_scope": self.bradesco_api_scope,
            "bradesco_api_feature_toggle": self.bradesco_api_feature_toggle,
            "bradesco_api_token_extra": self.bradesco_api_token_extra,
            "bradesco_api_cert_path": (
                str(self.bradesco_api_cert_path) if self.bradesco_api_cert_path else ""
            ),
            "bradesco_api_key_path": (
                str(self.bradesco_api_key_path) if self.bradesco_api_key_path else ""
            ),
            "bradesco_api_ca_bundle": (
                str(self.bradesco_api_ca_bundle) if self.bradesco_api_ca_bundle else ""
            ),
            "bradesco_api_verify_tls": self.bradesco_api_verify_tls,
            "bradesco_api_timeout_ms": self.bradesco_api_timeout_ms,
        }

    @property
    def allianz_context(self) -> dict[str, object]:
        return {
            "allianz_state_path": str(self.allianz_state_path),
            "allianz_legacy_url": self.allianz_legacy_url,
            "allianz_export_url": self.allianz_export_url,
            "allianz_headless": self.allianz_headless,
            "allianz_timeout_ms": self.allianz_timeout_ms,
            "allianz_max_pages": self.allianz_max_pages,
        }

    @property
    def plugin_context(self) -> dict[str, object]:
        """Contexto compartilhado por todos os plugins embutidos."""
        return {**self.bradesco_context, **self.allianz_context}
