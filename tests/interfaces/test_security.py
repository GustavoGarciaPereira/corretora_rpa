from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

import corretor.interfaces.web as web_package
from corretor.domain.entities import RawInstallment
from corretor.domain.errors import AdapterError
from corretor.interfaces.web.access import (
    HOST_NOT_ALLOWED_DETAIL,
    LOCAL_ONLY_DETAIL,
    is_allowed_host,
)
from corretor.interfaces.web.app import create_app


def _post(client, url, **kwargs):
    if "corretor_csrf" not in client.cookies:
        client.get("/health")
    headers = dict(kwargs.pop("headers", None) or {})
    headers.setdefault("X-CSRF-Token", client.cookies.get("corretor_csrf", ""))
    return client.post(url, headers=headers, **kwargs)


def local_only_settings(settings):
    return settings.model_copy(update={"session_renewal_local_only": True})


def test_auto_renew_bloqueado_fora_do_loopback(settings) -> None:
    app = create_app(local_only_settings(settings))

    with TestClient(app, client=("10.0.0.5", 50000)) as client:
        assert _post(client, "/collect?auto_renew=true").status_code == 403
        assert _post(client, "/collect/demo?auto_renew=true").status_code == 403
        assert _post(client, "/plugins/demo/collect?auto_renew=true").status_code == 403


def test_coleta_bloqueada_fora_do_loopback_mesmo_sem_auto_renew(settings) -> None:
    app = create_app(local_only_settings(settings))

    with TestClient(app, client=("10.0.0.5", 50000)) as client:
        response = _post(client, "/collect/demo?auto_renew=false")
        assert response.status_code == 403
        assert response.json()["detail"] == LOCAL_ONLY_DETAIL


def test_painel_bloqueado_fora_do_loopback(settings) -> None:
    app = create_app(settings)

    with TestClient(app, client=("10.0.0.5", 50000)) as client:
        assert client.get("/").status_code == 403
        assert client.get("/export.csv").status_code == 403
        assert _post(client, "/mark-overdue").status_code == 403
        assert client.get("/health").status_code == 200

        html = client.get("/", headers={"Accept": "text/html"})
        assert html.status_code == 403
        assert "Acesso restrito" in html.text


def test_favicon_e_headers_de_seguranca(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        favicon = client.get("/favicon.ico", follow_redirects=False)
        assert favicon.status_code == 308
        assert favicon.headers["location"] == "/static/favicon.svg"

        home = client.get("/")
        assert home.status_code == 200
        assert home.headers["x-content-type-options"] == "nosniff"
        assert home.headers["x-frame-options"] == "DENY"
        assert home.headers["referrer-policy"] == "same-origin"
        assert "content-security-policy" in home.headers
        assert home.headers["cache-control"] == "no-store"


def test_csp_endurecida_sem_inline_e_dominios_externos(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        home = client.get("/")
        csp = home.headers["content-security-policy"]

        assert "unsafe-inline" not in csp
        assert "cdn.jsdelivr.net" not in csp
        assert "fastapi.tiangolo.com" not in csp
        assert "script-src 'self'" in csp
        assert "style-src 'self'" in csp
        assert "frame-ancestors 'none'" in csp
        assert 'name="htmx-config"' in home.text
        assert "/static/app.js" in home.text
        app_js = client.get("/static/app.js")
        assert app_js.status_code == 200
        assert "data-confirm" in app_js.text


def test_templates_sem_handlers_inline_ou_estilos_inline() -> None:
    templates_dir = Path(web_package.__file__).resolve().parent / "templates"
    for path in templates_dir.rglob("*.html"):
        content = path.read_text(encoding="utf-8")
        assert not re.search(r"\son[a-z]+\s*=", content, re.IGNORECASE), path
        assert not re.search(r"\sstyle\s*=", content, re.IGNORECASE), path
        assert not re.search(r"<script(?![^>]*\bsrc=)", content, re.IGNORECASE), path


def test_host_forjado_rejeitado_contra_dns_rebinding(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        forged = {"Host": "attacker.example:8000"}
        assert client.get("/", headers=forged).status_code == 403
        assert client.get("/export.csv", headers=forged).status_code == 403
        assert client.get("/health", headers=forged).status_code == 403
        tampered = _post(
            client,
            "/mark-overdue",
            headers={"Host": "attacker.example:8000", "Origin": "http://attacker.example:8000"},
        )
        assert tampered.status_code == 403
        assert tampered.json()["detail"] == HOST_NOT_ALLOWED_DETAIL


def test_hosts_locais_e_configurados_sao_aceitos(settings) -> None:
    configured = settings.model_copy(
        update={
            "panel_allowed_hosts": "localhost,127.0.0.1,[::1],painel.corretora.local",
        }
    )
    app = create_app(configured)

    with TestClient(app) as client:
        for host in (
            "localhost:8000",
            "127.0.0.1:8000",
            "[::1]:8000",
            "painel.corretora.local:8443",
        ):
            assert client.get("/", headers={"Host": host}).status_code == 200, host


def test_helper_de_host_rejeita_formatos_invalidos() -> None:
    allowed = "localhost,127.0.0.1,[::1]"

    assert is_allowed_host("localhost:8000", allowed) is True
    assert is_allowed_host("[::1]", allowed) is True
    assert is_allowed_host("localhost.evil.example", allowed) is False
    assert is_allowed_host("localhost@evil.example", allowed) is False
    assert is_allowed_host("localhost/evil", allowed) is False
    assert is_allowed_host("", allowed) is False
    assert is_allowed_host("localhost:porta", allowed) is False


def test_auto_renew_permitido_no_loopback(settings) -> None:
    app = create_app(local_only_settings(settings))

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = _post(client, "/collect")
        assert response.status_code == 200


def test_origin_de_terceiro_rejeitada_em_post(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        rejected = _post(client, "/mark-overdue", headers={"Origin": "https://evil.example"})
        assert rejected.status_code == 403
        assert "Origem não permitida" in rejected.text

        null_origin = _post(client, "/mark-overdue", headers={"Origin": "null"})
        assert null_origin.status_code == 403

        invalid_port = _post(client, "/mark-overdue", headers={"Origin": "http://testserver:bad"})
        assert invalid_port.status_code == 403

        no_origin = _post(client, "/mark-overdue")
        assert no_origin.status_code == 200

        same_origin = _post(client, "/mark-overdue", headers={"Origin": "http://testserver"})
        assert same_origin.status_code == 200


def test_get_com_origin_de_terceiro_nao_e_rejeitado(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        response = client.get("/", headers={"Origin": "https://evil.example"})
        assert response.status_code == 200


def test_x_forwarded_for_nao_burla_gate_de_loopback(settings) -> None:
    app = create_app(local_only_settings(settings))

    with TestClient(app, client=("10.0.0.5", 50000)) as client:
        response = _post(
            client,
            "/sessions/bradesco/renew",
            headers={"X-Forwarded-For": "127.0.0.1"},
        )
        assert response.status_code == 403


def test_documentacao_aberta_em_desenvolvimento(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        assert client.get("/docs").status_code == 200
        assert client.get("/redoc").status_code == 200
        assert client.get("/openapi.json").status_code == 200


def test_documentacao_fechada_em_producao(settings) -> None:
    production = settings.model_copy(update={"environment": "production"})
    app = create_app(production)

    with TestClient(app) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404


class MaliciousBoletoAdapter:
    def fetch_pending(self) -> list[RawInstallment]:
        return [
            RawInstallment(
                policy_number="0001",
                insured_name="Cliente Fictício",
                branch="Auto",
                installment_number=1,
                due_date=date(2026, 12, 10),
                amount_cents=10_000,
                boleto_url="javascript:alert(1)",
            )
        ]


class FormulaAdapter:
    def fetch_pending(self) -> list[RawInstallment]:
        return [
            RawInstallment(
                policy_number="FORMULA-1",
                insured_name="=SOMA(1,1)",
                branch="Auto",
                installment_number=1,
                due_date=date(2026, 12, 11),
                amount_cents=10_000,
                producer="@PRODUTOR",
            )
        ]


def test_exportacao_neutraliza_formulas(settings, monkeypatch) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        monkeypatch.setattr(container.plugins, "get", lambda slug: FormulaAdapter())
        _post(client, "/collect/demo?auto_renew=false")

        exports = (client.get("/export.csv"), client.get("/export-planilha.csv"))
        for response in exports:
            assert response.status_code == 200
            assert ";'=SOMA(1,1);" in response.text
            assert ";=SOMA(1,1);" not in response.text
            assert ";'@PRODUTOR;" in response.text
            assert ";@PRODUTOR;" not in response.text


class UrlErrorAdapter:
    def fetch_pending(self) -> list[RawInstallment]:
        raise AdapterError("falha em https://portal.example/x?token=SEGREDO123")


def test_erro_de_coleta_com_url_sensivel_e_redigido(settings, monkeypatch) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        monkeypatch.setattr(container.plugins, "get", lambda slug: UrlErrorAdapter())

        response = _post(client, "/collect/demo?auto_renew=false")
        assert response.status_code == 200

        with container.session() as store:
            runs = store.list_runs()
        assert runs
        assert all("SEGREDO123" not in (run.error or "") for run in runs)
        assert any("redacted" in (run.error or "").lower() for run in runs)

        runs_page = client.get("/runs")
        assert runs_page.status_code == 200
        assert "SEGREDO123" not in runs_page.text
        assert "redacted" in runs_page.text.lower()


def test_boleto_com_scheme_perigoso_nao_vira_link(settings, monkeypatch) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        monkeypatch.setattr(container.plugins, "get", lambda slug: MaliciousBoletoAdapter())

        collected = _post(client, "/collect/demo?auto_renew=false")
        assert collected.status_code == 200
        assert "javascript:alert" not in collected.text

        with container.session() as store:
            from corretor.application.dto import PendencyFilters

            rows = store.list_pendencies(PendencyFilters(), container.clock.today())
            target = next(row for row in rows if row.policy_number == "0001")

        detail = client.get(f"/pendencies/{target.id}")
        assert detail.status_code == 200
        assert "javascript:alert" not in detail.text
