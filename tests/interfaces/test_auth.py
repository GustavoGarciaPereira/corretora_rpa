from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from corretor.application.logic.auth import create_session_token, hash_password
from corretor.infrastructure.config import Settings
from corretor.infrastructure.credentials import CredentialsError
from corretor.interfaces.web.app import create_app
from corretor.interfaces.web.auth import SESSION_COOKIE, sanitize_next_path

PASSWORD = "senha-de-teste-longa"
PASSWORD_HASH = hash_password(PASSWORD)
SECRET = "segredo-de-sessao-de-teste-com-mais-de-32-caracteres"


def auth_settings(settings: Settings, **updates: object) -> Settings:
    values: dict[str, object] = {
        "auth_enabled": True,
        "auth_username": "operador",
        "auth_password_hash": SecretStr(PASSWORD_HASH),
        "auth_session_secret": SecretStr(SECRET),
        "auth_credential_source": "env",
        "auth_login_max_attempts": 3,
        "auth_login_lockout_seconds": 60,
        "auth_session_ttl_minutes": 30,
    }
    values.update(updates)
    return settings.model_copy(update=values)


def _csrf(client: TestClient) -> str:
    if "corretor_csrf" not in client.cookies:
        client.get("/login")
    return client.cookies.get("corretor_csrf", "")


def _login(
    client: TestClient,
    *,
    username: str = "operador",
    password: str = PASSWORD,
    next_path: str = "",
    follow_redirects: bool = False,
):
    token = _csrf(client)
    data = {"username": username, "password": password, "csrf_token": token}
    if next_path:
        data["next"] = next_path
    return client.post("/login", data=data, follow_redirects=follow_redirects)


def test_rotas_publicas_e_rotas_protegidas(settings) -> None:
    app = create_app(auth_settings(settings))

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/healthz").status_code == 200
        assert client.get("/static/style.css").status_code == 200
        assert client.get("/favicon.ico", follow_redirects=False).status_code == 308

        assert client.get("/", follow_redirects=False).headers["location"] == "/login"
        for path in ("/planilha", "/relatorios", "/runs", "/plugins", "/sessions"):
            response = client.get(path, follow_redirects=False)
            assert response.status_code == 303, path
            assert response.headers["location"] == f"/login?next={path}"

        query_link = client.get("/planilha?status=ABERTAS", follow_redirects=False)
        assert query_link.status_code == 303
        assert query_link.headers["location"].startswith("/login?next=/planilha")

        assert client.get("/export.csv", follow_redirects=False).status_code == 303
        assert client.post("/mark-overdue", follow_redirects=False).status_code == 303

        htmx = client.get("/dashboard", headers={"HX-Request": "true"})
        assert htmx.status_code == 200
        assert htmx.headers["HX-Redirect"] == "/login"
        assert htmx.text == ""

        login = client.get("/login")
        assert login.status_code == 200
        soup = BeautifulSoup(login.text, "html.parser")
        assert soup.select_one("#login-username") is not None
        assert soup.select_one("#login-password") is not None
        assert soup.select_one("input[name='csrf_token']") is not None
        assert "Entrar no painel" in login.text
        assert "Sair" not in login.text


def test_login_valido_cria_cookie_e_acessa_painel(settings) -> None:
    app = create_app(auth_settings(settings))

    with TestClient(app) as client:
        response = _login(client)

        assert response.status_code == 303
        assert response.headers["location"] == "/"
        cookie_header = response.headers["set-cookie"].lower()
        assert SESSION_COOKIE in cookie_header
        assert "httponly" in cookie_header
        assert "samesite=lax" in cookie_header
        assert "max-age=1800" in cookie_header
        attributes = [part.strip() for part in cookie_header.split(";")[1:]]
        assert "secure" not in attributes
        session_cookie = client.cookies.get(SESSION_COOKIE)
        assert session_cookie

        home = client.get("/")
        assert home.status_code == 200
        assert "Sair" in home.text
        assert "operador" in home.text
        assert "Entrar no painel" not in home.text

        token = client.cookies.get("corretor_csrf")
        action = client.post("/mark-overdue", headers={"X-CSRF-Token": token})
        assert action.status_code == 200

        logout = client.post(
            "/logout",
            headers={"X-CSRF-Token": token},
            follow_redirects=False,
        )
        assert logout.status_code == 303
        assert logout.headers["location"] == "/login"
        assert not client.cookies.get(SESSION_COOKIE)
        assert client.get("/", follow_redirects=False).status_code == 303


def test_login_usa_csrf_disponivel_para_os_formularios(settings) -> None:
    app = create_app(auth_settings(settings))

    with TestClient(app) as client:
        page = client.get("/login")
        soup = BeautifulSoup(page.text, "html.parser")
        hidden = soup.select_one("input[name='csrf_token']")
        assert hidden is not None
        assert hidden.get("value") == client.cookies.get("corretor_csrf")


def test_login_invalido_retorna_mensagem_generica(settings) -> None:
    app = create_app(auth_settings(settings))

    with TestClient(app) as client:
        response = _login(client, password="senha-errada")
        assert response.status_code == 401
        assert "Usuário ou senha inválidos" in response.text
        assert "senha-errada" not in response.text
        assert client.cookies.get(SESSION_COOKIE) is None

        wrong_user = _login(client, username="ninguem")
        assert wrong_user.status_code == 401
        assert "Usuário ou senha inválidos" in wrong_user.text

        missing_password = _login(client, password="")
        assert missing_password.status_code == 401


def test_rate_limit_bloqueia_tentativas_apos_max(settings) -> None:
    app = create_app(auth_settings(settings, auth_login_max_attempts=2))

    with TestClient(app) as client:
        assert _login(client, password="errada-1").status_code == 401
        assert _login(client, password="errada-2").status_code == 401

        blocked = _login(client)
        assert blocked.status_code == 429
        assert blocked.headers["retry-after"].isdigit()
        assert int(blocked.headers["retry-after"]) > 0
        assert "Muitas tentativas de login" in blocked.text
        assert client.cookies.get(SESSION_COOKIE) is None


def test_login_e_logout_exigem_csrf(settings) -> None:
    app = create_app(auth_settings(settings))

    with TestClient(app) as client:
        client.get("/login")
        missing = client.post(
            "/login",
            data={"username": "operador", "password": PASSWORD},
            follow_redirects=False,
        )
        assert missing.status_code == 403
        assert "Token CSRF" in missing.text

        token = client.cookies.get("corretor_csrf")
        assert _login(client).status_code == 303
        no_csrf_logout = client.post("/logout", follow_redirects=False)
        assert no_csrf_logout.status_code == 403

        cross_origin = client.post(
            "/login",
            data={"username": "operador", "password": PASSWORD, "csrf_token": token},
            headers={"Origin": "https://evil.example"},
            follow_redirects=False,
        )
        assert cross_origin.status_code == 403
        assert "Origem não permitida" in cross_origin.text


def test_cookie_de_sessao_e_secure_em_https(settings) -> None:
    app = create_app(auth_settings(settings))

    with TestClient(app, base_url="https://testserver") as client:
        page = client.get("/login")
        assert page.status_code == 200
        assert "strict-transport-security" in page.headers
        token = client.cookies.get("corretor_csrf")
        response = client.post(
            "/login",
            data={"username": "operador", "password": PASSWORD, "csrf_token": token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        cookie_header = response.headers["set-cookie"].lower()
        attributes = [part.strip() for part in cookie_header.split(";")[1:]]
        assert "secure" in attributes


def test_next_path_seguro_e_redirecionamento(settings) -> None:
    assert sanitize_next_path(None) == "/"
    assert sanitize_next_path("/planilha?status=ABERTAS") == "/planilha?status=ABERTAS"
    assert sanitize_next_path("//evil.example") == "/"
    assert sanitize_next_path("https://evil.example/x") == "/"
    assert sanitize_next_path("/\\evil.example") == "/"
    assert sanitize_next_path("/%2f%2fevil.example") == "/"
    assert sanitize_next_path("/login") == "/"
    assert sanitize_next_path("/logout") == "/"

    app = create_app(auth_settings(settings))
    with TestClient(app) as client:
        page = client.get("/login?next=/planilha")
        assert 'name="next" value="/planilha"' in page.text
        ok = _login(client, next_path="/planilha")
        assert ok.status_code == 303
        assert ok.headers["location"] == "/planilha"

        evil = _login(client, next_path="//evil.example")
        assert evil.status_code == 303
        assert evil.headers["location"] == "/"


def test_sessao_expirada_adulterada_ou_senha_trocada(settings) -> None:
    app = create_app(auth_settings(settings))
    now = datetime.now(UTC)

    with TestClient(app) as client:
        expired = create_session_token(
            "operador",
            PASSWORD_HASH,
            SECRET,
            ttl_seconds=60,
            now=now - timedelta(hours=2),
        )
        client.cookies.set(SESSION_COOKIE, expired)
        assert client.get("/", follow_redirects=False).status_code == 303

        client.cookies.set(SESSION_COOKIE, "invalido.assinatura")
        assert client.get("/", follow_redirects=False).status_code == 303

    changed_app = create_app(
        auth_settings(settings, auth_password_hash=SecretStr(hash_password("nova-senha-longa")))
    )
    with TestClient(changed_app) as client:
        old_token = create_session_token(
            "operador", PASSWORD_HASH, SECRET, ttl_seconds=600, now=now
        )
        client.cookies.set(SESSION_COOKIE, old_token)
        assert client.get("/", follow_redirects=False).status_code == 303


def test_login_desativado_por_padrao_nao_exige_sessao(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        login = client.get("/login", follow_redirects=False)
        assert login.status_code == 303
        assert login.headers["location"] == "/"
        token = client.cookies.get("corretor_csrf")
        logout = client.post(
            "/logout",
            headers={"X-CSRF-Token": token},
            follow_redirects=False,
        )
        assert logout.status_code == 303
        assert logout.headers["location"] == "/"


def test_painel_fora_do_loopback_exige_auth_habilitado(settings) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, panel_local_only=False, auth_enabled=False)

    with pytest.raises(RuntimeError):
        create_app(settings.model_copy(update={"panel_local_only": False}))


def test_auth_habilitado_sem_credenciais_falha_no_startup(settings) -> None:
    with pytest.raises(CredentialsError):
        create_app(
            auth_settings(
                settings,
                auth_password_hash=None,
                auth_session_secret=None,
            )
        )
