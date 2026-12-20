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
        assert "Relatórios de gestão" in page.text
        assert "Aging por atraso" in page.text
        assert "Por seguradora" in page.text
        assert "Por produtor" in page.text
        assert "Seguradora Demo" in page.text
        assert "Beto" in page.text
        assert "Cássia" in page.text
        assert "Exportar relatório CSV" in page.text
        assert 'href="/relatorios"' in page.text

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
        assert "Nenhum resultado para estes filtros" in empty.text
        assert "Limpar filtros" in empty.text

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
