from __future__ import annotations

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.domain.enums import InsurerState, RunStatus
from corretor.interfaces.web.app import create_app


def test_digest_html_mostra_status_e_seguradoras(settings) -> None:
    enabled = settings.model_copy(update={"enable_scheduler": True})
    app = create_app(enabled)
    with TestClient(app) as client:
        container = app.state.container
        with container.session() as store:
            insurer = store.create_insurer("demo", "Seguradora Demo", "demo")
            run = store.start_run(insurer.id, container.clock.now())
            finished = container.clock.now()
            store.finish_run(
                run.id,
                RunStatus.SUCCESS,
                finished,
                2,
                2,
                0,
                "",
                "",
            )
            store.set_insurer_run_times(insurer.id, finished, finished)

        response = client.get("/digest")

        assert response.status_code == 200
        soup = BeautifulSoup(response.text, "html.parser")
        assert soup.select_one("[data-digest-state='ok'][data-alert-count='0']") is not None
        assert soup.select_one("[data-insurer-slug='demo'][data-state='OK']") is not None
        assert soup.select_one('a[href="/digest.txt"]') is not None
        assert response.headers["cache-control"] == "no-store"


def test_digest_alerta_quando_seguradora_falha(settings) -> None:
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

        response = client.get("/digest")

        assert response.status_code == 200
        soup = BeautifulSoup(response.text, "html.parser")
        demo_alert = soup.select_one(
            f"[data-alert-slug='demo'][data-alert-state='{InsurerState.FAILED.value}']"
        )
        assert demo_alert is not None
        assert soup.select_one("form[action='/collect/demo']") is not None
        assert "portal indisponível" in response.text


def test_digest_txt_retorna_resumo_texto_puro(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        with container.session() as store:
            store.create_insurer("demo", "Seguradora Demo", "demo")

        response = client.get("/digest.txt")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")
        assert response.headers["cache-control"] == "no-store"
        text = response.text
        assert "Corretor RPA — Resumo operacional" in text
        assert "Status: Atenção" in text
        assert "Seguradora Demo [Sem atualização]" in text
        assert "abertas=0, vencidas=0" in text


def test_nav_do_painel_tem_link_para_resumo(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/")

        assert response.status_code == 200
        assert 'href="/digest"' in response.text
