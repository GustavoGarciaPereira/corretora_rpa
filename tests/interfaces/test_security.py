from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from corretor.domain.entities import RawInstallment
from corretor.interfaces.web.access import LOCAL_ONLY_DETAIL
from corretor.interfaces.web.app import create_app


def local_only_settings(settings):
    return settings.model_copy(update={"session_renewal_local_only": True})


def test_auto_renew_bloqueado_fora_do_loopback(settings) -> None:
    app = create_app(local_only_settings(settings))

    with TestClient(app, client=("10.0.0.5", 50000)) as client:
        assert client.post("/collect?auto_renew=true").status_code == 403
        assert client.post("/collect/demo?auto_renew=true").status_code == 403
        assert client.post("/plugins/demo/collect?auto_renew=true").status_code == 403


def test_coleta_bloqueada_fora_do_loopback_mesmo_sem_auto_renew(settings) -> None:
    app = create_app(local_only_settings(settings))

    with TestClient(app, client=("10.0.0.5", 50000)) as client:
        response = client.post("/collect/demo?auto_renew=false")
        assert response.status_code == 403
        assert response.json()["detail"] == LOCAL_ONLY_DETAIL


def test_painel_bloqueado_fora_do_loopback(settings) -> None:
    app = create_app(settings)

    with TestClient(app, client=("10.0.0.5", 50000)) as client:
        assert client.get("/").status_code == 403
        assert client.get("/export.csv").status_code == 403
        assert client.post("/mark-overdue").status_code == 403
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
        assert home.headers["referrer-policy"] == "no-referrer"
        assert "content-security-policy" in home.headers
        assert home.headers["cache-control"] == "no-store"


def test_auto_renew_permitido_no_loopback(settings) -> None:
    app = create_app(local_only_settings(settings))

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = client.post("/collect")
        assert response.status_code == 200


def test_origin_de_terceiro_rejeitada_em_post(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        rejected = client.post("/mark-overdue", headers={"Origin": "https://evil.example"})
        assert rejected.status_code == 403
        assert "Origem não permitida" in rejected.text

        null_origin = client.post("/mark-overdue", headers={"Origin": "null"})
        assert null_origin.status_code == 403

        invalid_port = client.post("/mark-overdue", headers={"Origin": "http://testserver:bad"})
        assert invalid_port.status_code == 403

        no_origin = client.post("/mark-overdue")
        assert no_origin.status_code == 200

        same_origin = client.post("/mark-overdue", headers={"Origin": "http://testserver"})
        assert same_origin.status_code == 200


def test_get_com_origin_de_terceiro_nao_e_rejeitado(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        response = client.get("/", headers={"Origin": "https://evil.example"})
        assert response.status_code == 200


def test_x_forwarded_for_nao_burla_gate_de_loopback(settings) -> None:
    app = create_app(local_only_settings(settings))

    with TestClient(app, client=("10.0.0.5", 50000)) as client:
        response = client.post(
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
        client.post("/collect/demo?auto_renew=false")

        exports = (client.get("/export.csv"), client.get("/export-planilha.csv"))
        for response in exports:
            assert response.status_code == 200
            assert ";'=SOMA(1,1);" in response.text
            assert ";=SOMA(1,1);" not in response.text
            assert ";'@PRODUTOR;" in response.text
            assert ";@PRODUTOR;" not in response.text


def test_boleto_com_scheme_perigoso_nao_vira_link(settings, monkeypatch) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        monkeypatch.setattr(container.plugins, "get", lambda slug: MaliciousBoletoAdapter())

        collected = client.post("/collect/demo?auto_renew=false")
        assert collected.status_code == 200
        assert "javascript:alert" not in collected.text

        with container.session() as store:
            from corretor.application.dto import PendencyFilters

            rows = store.list_pendencies(PendencyFilters(), container.clock.today())
            target = next(row for row in rows if row.policy_number == "0001")

        detail = client.get(f"/pendencies/{target.id}")
        assert detail.status_code == 200
        assert "javascript:alert" not in detail.text
