from __future__ import annotations

from fastapi.testclient import TestClient

from corretor.infrastructure.container import Container
from corretor.interfaces.web.app import create_app


def test_startup_producao_registra_seguradoras_com_sessao(settings) -> None:
    production = settings.model_copy(update={"environment": "production"})
    container = Container(production)
    try:
        container.initialize()

        with container.session() as store:
            slugs = {insurer.slug for insurer in store.list_insurers()}
        assert slugs == {"allianz", "bradesco"}

        container.initialize()
        with container.session() as store:
            assert len(store.list_insurers()) == 2
        collectable = container.collectable_insurers(include_discovery=True)
        assert {slug for slug, _ in collectable} == {"allianz", "bradesco"}
    finally:
        container.shutdown()


def test_conexoes_mostra_portais_em_instalacao_limpa(settings) -> None:
    production = settings.model_copy(update={"environment": "production"})
    app = create_app(production)

    with TestClient(app) as client:
        page = client.get("/sessions")

        assert page.status_code == 200
        assert "Bradesco Seguros" in page.text
        assert "Allianz Seguros" in page.text
