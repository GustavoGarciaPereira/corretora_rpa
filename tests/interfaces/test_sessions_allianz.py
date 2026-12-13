from __future__ import annotations

from fastapi.testclient import TestClient

from corretor.interfaces.web.app import create_app


def test_sessions_mostra_renovacao_manual_da_allianz(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        with app.state.container.session() as store:
            store.create_insurer("allianz", "Allianz Seguros", "allianz")
        response = client.get("/sessions")
        assert response.status_code == 200
        assert "Allianz Seguros" in response.text
        assert "Renovar manualmente" in response.text
        assert "tools/discover_portal.py" in response.text
        assert "Gestão → Financeiro → Gestão de Parcelas" in response.text

        status = client.get("/sessions/allianz/renew/status")
        assert status.status_code == 200
        assert 'id="renewal-status"' in status.text

        watch = client.get("/renewal/allianz/status")
        assert watch.status_code == 200
        assert "renewal-watch-allianz" in watch.text


def test_forcar_expiracao_da_allianz_usa_caminho_temporario(settings) -> None:
    settings.allianz_state_path.write_text("{}", encoding="utf-8")
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post("/sessions/allianz/expire", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/sessions?expired=1"
        assert not settings.allianz_state_path.exists()
