from __future__ import annotations

from pathlib import Path

from corretor.infrastructure.config.settings import Settings
from corretor.infrastructure.plugin_config import (
    build_plugin_context,
    manifest_for_slug,
)
from corretor.infrastructure.session_factory import resolve_renewal_profile


def test_contexto_allianz_tem_defaults() -> None:
    settings = Settings(_env_file=None)
    context = build_plugin_context(settings).settings

    assert str(context["allianz_state_path"]).endswith("allianz.json")
    assert str(context["allianz_legacy_url"]).endswith("/drbl13/avencer/control.do")
    assert str(context["allianz_export_url"]).endswith("/GerarArquivoServlet")
    assert context["allianz_headless"] is False
    assert context["allianz_timeout_ms"] == 60_000
    assert context["allianz_max_pages"] == 50


def test_contexto_de_plugins_mescla_bradesco_e_allianz() -> None:
    context = build_plugin_context(Settings(_env_file=None)).settings

    assert "bradesco_state_path" in context
    assert "allianz_state_path" in context
    assert "allianz_timeout_ms" in context


def test_env_sobrescreve_caminho_da_sessao_allianz(monkeypatch, tmp_path: Path) -> None:
    state = tmp_path / "sessao-allianz.json"
    monkeypatch.setenv("ALLIANZ_STATE_PATH", str(state))

    settings = Settings(_env_file=None)
    manifest = manifest_for_slug(settings, "allianz")
    assert manifest is not None
    profile = resolve_renewal_profile(settings, manifest)

    assert profile.state_path == state
