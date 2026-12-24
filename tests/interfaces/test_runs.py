from __future__ import annotations

from datetime import timedelta

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.domain.enums import RunStatus
from corretor.interfaces.web.app import create_app


def _add_run(
    store,
    insurer,
    started_at,
    *,
    seconds: int,
    status: RunStatus = RunStatus.SUCCESS,
    error: str = "",
    evidence_path: str = "",
    items: int = 0,
) -> None:
    run = store.start_run(insurer.id, started_at)
    store.finish_run(
        run.id,
        status=status,
        finished_at=started_at + timedelta(seconds=seconds),
        items_found=items,
        new_count=0,
        resolved_count=0,
        error=error,
        evidence_path=evidence_path,
    )


def test_coletas_mostra_duracao_filtros_e_parcial_htmx(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        with container.session() as store:
            store.create_insurer("allianz", "Allianz Seguros", "allianz")
            store.create_insurer("bradesco", "Bradesco Seguros", "bradesco")
            allianz = store.get_insurer_by_slug("allianz")
            bradesco = store.get_insurer_by_slug("bradesco")
            now = container.clock.now()
            _add_run(
                store,
                bradesco,
                now - timedelta(hours=1),
                seconds=45,
                status=RunStatus.FAILED,
                error="sessão do Bradesco expirada",
                evidence_path="data/evidence/000001-bradesco.json",
            )
            _add_run(
                store,
                allianz,
                now - timedelta(days=2),
                seconds=125,
                status=RunStatus.SUCCESS,
                items=3,
            )
            _add_run(
                store,
                bradesco,
                now - timedelta(days=40),
                seconds=90,
                status=RunStatus.SUCCESS,
            )

        full = client.get("/runs")
        assert full.status_code == 200
        soup = BeautifulSoup(full.text, "html.parser")
        form = soup.select_one("#filters")
        assert form is not None
        assert form.get("hx-get") == "/runs"
        assert form.get("hx-target") == "#runs-content"
        assert form.get("hx-trigger") == "change from:(#filters select)"
        assert soup.select_one("#insurer") is not None
        assert soup.select_one("#status") is not None
        assert soup.select_one("#period") is not None
        assert "45s" in full.text
        assert "2min 5s" in full.text
        assert "1min 30s" in full.text
        pagination = soup.select_one(".pagination")
        assert pagination is not None
        assert pagination["data-start"] == "1"
        assert pagination["data-end"] == "3"
        assert pagination["data-total"] == "3"
        assert pagination["data-page"] == "1"
        assert pagination["data-total-pages"] == "1"

        failed = client.get("/runs", params={"insurer": "bradesco", "status": "FAILED"})
        assert failed.status_code == 200
        failed_soup = BeautifulSoup(failed.text, "html.parser")
        rows = failed_soup.select("#runs-content table.data tbody tr")
        assert len(rows) == 1
        assert "sessão do Bradesco expirada" in rows[0].get_text()
        error_cell = rows[0].select_one(".error-cell")
        assert error_cell is not None
        assert error_cell.select_one("pre") is None
        assert error_cell.get_text().count("sessão do Bradesco expirada") == 1
        evidence = error_cell.select_one("code")
        assert evidence is not None
        assert evidence.get_text(strip=True) == "data/evidence/000001-bradesco.json"
        assert failed_soup.select_one("#runs-filter-actions a[data-action='clear-filters']")

        recent = client.get("/runs", params={"period": "7"})
        recent_soup = BeautifulSoup(recent.text, "html.parser")
        assert len(recent_soup.select("#runs-content table.data tbody tr")) == 2
        assert "1min 30s" not in recent.text

        partial = client.get(
            "/runs",
            params={"status": "SUCCESS"},
            headers={"HX-Request": "true"},
        )
        assert partial.status_code == 200
        assert "<html" not in partial.text
        partial_soup = BeautifulSoup(partial.text, "html.parser")
        actions = partial_soup.select_one("#runs-filter-actions")
        assert actions is not None
        assert actions.get("hx-swap-oob") == "true"
        assert actions.select_one("a[data-action='clear-filters']") is not None
        assert len(partial_soup.select("table.data tbody tr")) == 2


def test_coletas_mostra_erro_longo_truncado_no_resumo_e_completo_no_detalhe(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        long_error = "falha " + ("detalhe muito longo " * 8)
        with container.session() as store:
            store.create_insurer("allianz", "Allianz Seguros", "allianz")
            allianz = store.get_insurer_by_slug("allianz")
            _add_run(
                store,
                allianz,
                container.clock.now() - timedelta(minutes=5),
                seconds=2,
                status=RunStatus.NEEDS_ATTENTION,
                error=long_error,
            )

        page = client.get("/runs")
        assert page.status_code == 200
        soup = BeautifulSoup(page.text, "html.parser")
        error_cell = soup.select_one(".error-cell")
        assert error_cell is not None
        summary = error_cell.select_one("summary")
        pre = error_cell.select_one("pre")
        assert summary is not None and pre is not None
        assert len(summary.get_text()) < len(long_error)
        assert pre.get_text() == long_error


def test_coletas_pagina_e_preserva_filtros(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        with container.session() as store:
            store.create_insurer("bradesco", "Bradesco Seguros", "bradesco")
            bradesco = store.get_insurer_by_slug("bradesco")
            now = container.clock.now()
            for index in range(25):
                _add_run(
                    store,
                    bradesco,
                    now - timedelta(minutes=index + 1),
                    seconds=10,
                )

        first = client.get("/runs", params={"insurer": "bradesco"})
        assert first.status_code == 200
        first_soup = BeautifulSoup(first.text, "html.parser")
        assert len(first_soup.select("#runs-content table.data tbody tr")) == 20
        first_pagination = first_soup.select_one(".pagination")
        assert first_pagination is not None
        assert first_pagination["data-start"] == "1"
        assert first_pagination["data-end"] == "20"
        assert first_pagination["data-total"] == "25"
        assert first_pagination["data-page"] == "1"
        assert first_pagination["data-total-pages"] == "2"
        next_link = first_soup.select_one("a[data-action='next-page']")
        assert next_link is not None
        assert "page=2" in next_link["href"]
        assert "insurer=bradesco" in next_link["href"]

        second = client.get(next_link["href"])
        assert second.status_code == 200
        second_soup = BeautifulSoup(second.text, "html.parser")
        assert len(second_soup.select("#runs-content table.data tbody tr")) == 5
        second_pagination = second_soup.select_one(".pagination")
        assert second_pagination is not None
        assert second_pagination["data-start"] == "21"
        assert second_pagination["data-end"] == "25"
        assert second_pagination["data-page"] == "2"
        assert second_pagination["data-total-pages"] == "2"
        prev_link = second_soup.select_one("a[data-action='prev-page']")
        assert prev_link is not None
        assert "page=" not in prev_link["href"]

        clamped = client.get("/runs", params={"insurer": "bradesco", "page": 999})
        clamped_soup = BeautifulSoup(clamped.text, "html.parser")
        assert len(clamped_soup.select("#runs-content table.data tbody tr")) == 5
        clamped_pagination = clamped_soup.select_one(".pagination")
        assert clamped_pagination is not None
        assert clamped_pagination["data-page"] == "2"
        assert clamped_pagination["data-total-pages"] == "2"

        invalid_status = client.get("/runs", params={"status": "INVALIDO"})
        assert invalid_status.status_code == 200
        invalid_soup = BeautifulSoup(invalid_status.text, "html.parser")
        assert len(invalid_soup.select("#runs-content table.data tbody tr")) == 20

        invalid_page = client.get("/runs", params={"page": "abc"})
        assert invalid_page.status_code == 200
        invalid_page_soup = BeautifulSoup(invalid_page.text, "html.parser")
        assert len(invalid_page_soup.select("#runs-content table.data tbody tr")) == 20
        invalid_pagination = invalid_page_soup.select_one(".pagination")
        assert invalid_pagination is not None
        assert invalid_pagination["data-page"] == "1"
