from __future__ import annotations

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.interfaces.web.app import create_app


def test_get_emite_cookie_e_meta_csrf(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/")

        assert response.status_code == 200
        token = client.cookies.get("corretor_csrf")
        assert token and len(token) >= 20
        soup = BeautifulSoup(response.text, "html.parser")
        meta = soup.select_one('meta[name="csrf-token"]')
        assert meta is not None
        assert meta.get("content") == token
        set_cookie = response.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie
        assert "samesite=strict" in set_cookie


def test_post_sem_token_e_rejeitado(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        client.get("/")
        response = client.post("/mark-overdue")

        assert response.status_code == 403
        assert "Token CSRF" in response.text


def test_post_com_token_invalido_e_rejeitado(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        client.get("/")
        response = client.post(
            "/mark-overdue",
            headers={"X-CSRF-Token": "invalido"},
        )
        assert response.status_code == 403
        assert "Token CSRF inválido" in response.text


def test_post_com_header_csrf_valido(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        client.get("/")
        token = client.cookies.get("corretor_csrf")
        response = client.post("/mark-overdue", headers={"X-CSRF-Token": token})

        assert response.status_code == 200


def test_post_com_campo_form_csrf_valido(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        client.get("/")
        token = client.cookies.get("corretor_csrf")
        response = client.post("/mark-overdue", data={"csrf_token": token})

        assert response.status_code == 200


def test_origin_cruzado_continua_rejeitado_mesmo_com_csrf(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        client.get("/")
        token = client.cookies.get("corretor_csrf")
        response = client.post(
            "/mark-overdue",
            headers={"X-CSRF-Token": token, "Origin": "https://evil.example"},
        )

        assert response.status_code == 403
        assert "Origem não permitida" in response.text


def test_app_js_envia_csrf_em_htmx(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/static/app.js")

        assert response.status_code == 200
        assert "htmx:configRequest" in response.text
        assert "X-CSRF-Token" in response.text
