from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from corretor.infrastructure.plugins import scaffold_plugin
from corretor.interfaces.web.app import create_app


def test_plugins_mostra_onboarding_e_prontidao(tmp_path: Path, settings) -> None:
    plugins_root = tmp_path / "plugins"
    scaffold_plugin(plugins_root / "acme", "acme", "Acme Seguros")
    scaffold_plugin(plugins_root / "porto", "porto", "Porto Seguros", requires_session=True)
    custom = settings.model_copy(update={"plugin_paths": str(plugins_root)})
    app = create_app(custom)

    with TestClient(app) as client:
        page = client.get("/plugins")

    assert page.status_code == 200
    assert "Adicionar seguradora" in page.text
    assert "plugin new" in page.text
    assert "Acme Seguros" in page.text
    assert "Porto Seguros" in page.text
    assert "Pronto para homologar" in page.text
    assert "1 bloqueio para ativar" in page.text
    assert "login_url" in page.text
    assert "Prontidão para produção" in page.text
