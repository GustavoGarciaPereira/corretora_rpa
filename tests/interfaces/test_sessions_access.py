from __future__ import annotations

from fastapi.testclient import TestClient

from corretor.interfaces.web.app import create_app


def local_only_settings(settings):
    return settings.model_copy(update={"session_renewal_local_only": True})


def test_sessions_bloqueia_acesso_remoto(settings) -> None:
    app = create_app(local_only_settings(settings))

    with TestClient(app, client=("10.0.0.5", 50000)) as client:
        assert client.get("/sessions").status_code == 403
        assert client.post("/sessions/bradesco/renew").status_code == 403
        assert client.post("/sessions/bradesco/auto-login").status_code == 403
        assert client.post("/sessions/bradesco/expire").status_code == 403
        assert client.get("/sessions/bradesco/renew/status").status_code == 403
        assert client.get("/renewal/bradesco/status").status_code == 403


def test_sessions_permite_loopback(settings) -> None:
    app = create_app(local_only_settings(settings))

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = client.get("/sessions")
        assert response.status_code == 200
        assert "Conexões" in response.text


def test_sessions_permite_remoto_quando_configurado(settings) -> None:
    remote_settings = settings.model_copy(update={"panel_local_only": False})
    app = create_app(remote_settings)

    with TestClient(app, client=("10.0.0.5", 50000)) as client:
        assert client.get("/sessions").status_code == 200
