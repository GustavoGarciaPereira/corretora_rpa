from __future__ import annotations

from pathlib import Path

from bs4 import BeautifulSoup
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
    soup = BeautifulSoup(page.text, "html.parser")
    onboarding = soup.select_one("#onboarding")
    assert onboarding is not None
    assert onboarding.select_one("code") is not None
    acme = soup.select_one("[data-plugin-card='acme'][data-onboarding-ready='true']")
    assert acme is not None
    assert acme.select_one("[data-onboarding-badge='ready']") is not None
    porto = soup.select_one("[data-plugin-card='porto'][data-blocker-count='1']")
    assert porto is not None
    assert porto.select_one("[data-onboarding-badge='blocked']") is not None
    assert "login_url" in porto.get_text()


def test_receita_invalida_aparece_em_plugins_com_erro(tmp_path: Path, settings) -> None:
    root = tmp_path / "recipes"
    broken = root / "broken"
    broken.mkdir(parents=True)
    (broken / "manifest.yaml").write_text(
        "\n".join(
            [
                "slug: broken-recipe",
                "name: Receita Quebrada",
                "version: 0.1.0",
                "mode: recipe",
                "status: discovery",
                "capabilities:",
                "  - read_only",
            ]
        ),
        encoding="utf-8",
    )
    (broken / "recipe.yaml").write_text("version: 99\n", encoding="utf-8")
    custom = settings.model_copy(update={"plugin_paths": str(root)})
    app = create_app(custom)

    with TestClient(app) as client:
        page = client.get("/plugins")

    assert page.status_code == 200
    assert "recipe.yaml inválido" in page.text
    assert str(broken) in page.text
