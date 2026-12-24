from __future__ import annotations

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.interfaces.web.app import create_app


def test_relatorios_html_exportacao_e_filtros(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()

        page = client.get("/relatorios")
        assert page.status_code == 200
        soup = BeautifulSoup(page.text, "html.parser")
        assert soup.select_one("#aging-title") is not None
        assert soup.select_one("#insurer-report-title") is not None
        assert soup.select_one("#producer-report-title") is not None
        assert "Seguradora Demo" in page.text
        assert "Beto" in page.text
        assert "Cássia" in page.text
        export_link = soup.select_one("#report-filter-actions a[data-action='export-report']")
        assert export_link is not None
        assert export_link["href"].startswith("/export-relatorio.csv")
        assert soup.select_one('a[href="/relatorios"]') is not None

        csv_response = client.get("/export-relatorio.csv")
        assert csv_response.status_code == 200
        assert "text/csv" in csv_response.headers["content-type"]
        lines = csv_response.text.removeprefix("\ufeff").splitlines()
        assert lines[0].split(";")[:4] == ["Seguradora", "Tipo", "Segurado", "Apólice"]
        assert "Dias de atraso" in lines[0]
        assert len(lines) > 1
        assert "Seguradora Demo" in csv_response.text

        filtered = client.get(
            "/relatorios",
            params={"insurer": "demo", "producer": "Beto", "kind": "PARCELA"},
        )
        assert filtered.status_code == 200
        assert "insurer=demo" in filtered.text
        assert "producer=Beto" in filtered.text
        assert "kind=PARCELA" in filtered.text
        export_link = BeautifulSoup(filtered.text, "html.parser").select_one(
            "#report-filter-actions a"
        )
        assert export_link is not None
        assert "/export-relatorio.csv" in export_link["href"]
        assert "insurer=demo" in export_link["href"]

        empty = client.get("/relatorios", params={"insurer": "inexistente"})
        assert empty.status_code == 200
        empty_soup = BeautifulSoup(empty.text, "html.parser")
        assert empty_soup.select_one("tr[data-empty='filtered']") is not None
        assert empty_soup.select_one("#report-filter-actions a[data-action='clear-filters']")

        partial = client.get(
            "/relatorios", params={"insurer": "demo"}, headers={"HX-Request": "true"}
        )
        assert partial.status_code == 200
        assert "<html" not in partial.text
        assert 'hx-swap-oob="true"' in partial.text
        assert "report-filter-actions" in partial.text

        filtered_csv = client.get(
            "/export-relatorio.csv", params={"insurer": "demo", "producer": "Beto"}
        )
        assert filtered_csv.status_code == 200
        assert len(filtered_csv.text.removeprefix("\ufeff").splitlines()) >= 2
