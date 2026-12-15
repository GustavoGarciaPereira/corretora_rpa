from __future__ import annotations

import pytest
from pydantic import ValidationError

from corretor.infrastructure.config import Settings


def test_environment_default_e_production(monkeypatch) -> None:
    monkeypatch.delenv("ENVIRONMENT", raising=False)

    settings = Settings(_env_file=None)

    assert settings.environment == "production"


def test_environment_invalido_falha(monkeypatch) -> None:
    monkeypatch.delenv("ENVIRONMENT", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="staging")


def test_chave_desconhecida_falha(monkeypatch) -> None:
    monkeypatch.delenv("ENVIRONMENT", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, chave_desconhecida="x")


def test_novos_defaults_de_seguranca(monkeypatch) -> None:
    monkeypatch.delenv("ENVIRONMENT", raising=False)

    settings = Settings(_env_file=None)

    assert settings.panel_allowed_hosts == "localhost,127.0.0.1,[::1]"
    assert settings.screenshot_retention_days == 7
    assert str(settings.discovery_dir).endswith("data/discovery")
