from __future__ import annotations

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.interfaces.web.app import create_app


def _post(client, url, **kwargs):
    if "corretor_csrf" not in client.cookies:
        client.get("/health")
    headers = dict(kwargs.pop("headers", None) or {})
    headers.setdefault("X-CSRF-Token", client.cookies.get("corretor_csrf", ""))
    return client.post(url, headers=headers, **kwargs)


def test_sessions_mostra_renovacao_manual_da_allianz(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        with app.state.container.session() as store:
            store.create_insurer("allianz", "Allianz Seguros", "allianz")
        response = client.get("/sessions")
        assert response.status_code == 200
        soup = BeautifulSoup(response.text, "html.parser")
        card = soup.select_one("[data-session-card='allianz']")
        assert card is not None
        assert soup.select_one("form[hx-post='/sessions/allianz/renew']") is not None
        assert soup.select_one("details.advanced code") is not None

        status = client.get("/sessions/allianz/renew/status")
        assert status.status_code == 200
        status_soup = BeautifulSoup(status.text, "html.parser")
        assert status_soup.select_one("#renewal-status[data-renewal-status='idle']") is not None

        watch = client.get("/renewal/allianz/status")
        assert watch.status_code == 200
        watch_soup = BeautifulSoup(watch.text, "html.parser")
        assert (
            watch_soup.select_one("#renewal-watch-allianz[data-renewal-status='idle']") is not None
        )


def test_forcar_expiracao_da_allianz_usa_caminho_temporario(settings) -> None:
    settings.allianz_state_path.write_text("{}", encoding="utf-8")
    app = create_app(settings)
    with TestClient(app) as client:
        response = _post(client, "/sessions/allianz/expire", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/sessions?expired=1"
        assert not settings.allianz_state_path.exists()
