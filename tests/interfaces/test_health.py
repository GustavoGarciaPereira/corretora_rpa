from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from corretor.domain.enums import RunStatus
from corretor.infrastructure.persistence import SqlAlchemyStore
from corretor.interfaces.web.app import create_app


def test_health_503_quando_banco_esta_indisponivel(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        monkeypatch.setattr(app.state.container.db, "ping", lambda: False)

        response = client.get("/health")

        assert response.status_code == 503
        payload = response.json()
        assert payload["status"] == "unavailable"
        assert payload["database"] is False
        assert "database_unavailable" in payload["warnings"]


def test_health_503_quando_consulta_de_health_falha(settings, monkeypatch) -> None:
    app = create_app(settings)

    def broken_health(self, stale_before):
        raise OperationalError("SELECT", {}, Exception("banco caiu"))

    monkeypatch.setattr(SqlAlchemyStore, "list_insurer_health", broken_health)
    with TestClient(app) as client:
        response = client.get("/healthz")

        assert response.status_code == 503
        payload = response.json()
        assert payload["status"] == "unavailable"
        assert payload["database"] is False


def test_health_503_degradado_quando_ha_seguradora_em_falha(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        with container.session() as store:
            insurer = store.create_insurer("demo", "Seguradora Demo", "demo")
            run = store.start_run(insurer.id, container.clock.now())
            store.finish_run(
                run.id,
                RunStatus.FAILED,
                container.clock.now(),
                0,
                0,
                0,
                "portal indisponível",
                "",
            )

        response = client.get("/health")

        assert response.status_code == 503
        payload = response.json()
        assert payload["status"] == "degraded"
        assert payload["failed_insurers"] == ["demo"]
        assert payload["critical_insurers"] == ["demo"]


def test_health_ok_quando_banco_ok_e_nenhuma_seguradora_critica(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/healthz")

        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert response.json()["database"] is True
