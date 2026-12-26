from __future__ import annotations

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.domain.enums import RunStatus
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


def test_sessions_reexibe_renovacao_quando_sucesso_antigo_e_sessao_expirou(settings) -> None:
    settings.allianz_state_path.write_text("{}", encoding="utf-8")
    (settings.allianz_state_path.parent / "allianz-renewal.json").write_text(
        '{"status": "success", "message": "login concluído; sessão salva"}',
        encoding="utf-8",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        with container.session() as store:
            insurer = store.create_insurer("allianz", "Allianz Seguros", "allianz")
            now = container.clock.now()
            run = store.start_run(insurer.id, now, origin="web")
            store.finish_run(
                run.id,
                RunStatus.NEEDS_ATTENTION,
                now,
                0,
                0,
                0,
                "sessão da Allianz expirada; refaça o login manual",
                "",
            )
            store.set_insurer_run_times(insurer.id, now, None)

        response = client.get("/sessions")

        assert response.status_code == 200
        soup = BeautifulSoup(response.text, "html.parser")
        card = soup.select_one("[data-session-card='allianz']")
        assert card is not None
        assert "A conexão expirou de novo." in card.get_text()
        assert card.select_one("form[hx-post='/sessions/allianz/renew']") is not None


def test_forcar_expiracao_da_allianz_usa_caminho_temporario(settings) -> None:
    settings.allianz_state_path.write_text("{}", encoding="utf-8")
    app = create_app(settings)
    with TestClient(app) as client:
        response = _post(client, "/sessions/allianz/expire", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/sessions?expired=1"
        assert not settings.allianz_state_path.exists()
