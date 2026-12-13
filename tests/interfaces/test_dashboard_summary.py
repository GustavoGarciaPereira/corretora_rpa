from __future__ import annotations

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.application.dto import PendencyFilters
from corretor.interfaces.web.app import create_app


def summary_cards(html: str) -> tuple[list[int], list[str]]:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select(".cards .card")
    values = [int(card.select_one(".value").get_text(strip=True)) for card in cards]
    labels = [card.select_one(".label").get_text(" ", strip=True) for card in cards]
    return values, labels


def test_resumo_reflete_filtros_de_escopo(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()
        with app.state.container.session() as store:
            store.create_insurer("bradesco", "Bradesco Seguros", "bradesco")
            today = app.state.container.clock.today()
            stale = app.state.container.stale_before()

            global_summary = store.summary(today, stale)
            demo_summary = store.summary(today, stale, PendencyFilters(insurer_slug="demo"))
            bradesco_summary = store.summary(today, stale, PendencyFilters(insurer_slug="bradesco"))
            proposal_summary = store.summary(today, stale, PendencyFilters(kind="PROPOSTA"))
            closed_status_summary = store.summary(
                today, stale, PendencyFilters(status="REGULARIZADA")
            )

            assert global_summary.total_open == 5
            assert demo_summary.total_open == 5
            assert bradesco_summary.total_open == 0
            assert proposal_summary.total_open == 0
            assert closed_status_summary.total_open == 5
            assert global_summary.total_insurers == 2
            assert demo_summary.total_insurers == 1
            assert bradesco_summary.total_insurers == 1

        global_values, global_labels = summary_cards(client.get("/").text)
        assert global_values[0] == 5
        assert "de 2" in global_labels[3]

        demo_values, demo_labels = summary_cards(client.get("/", params={"insurer": "demo"}).text)
        assert demo_values[0] == 5
        assert "de 1" in demo_labels[3]

        bradesco_values, bradesco_labels = summary_cards(
            client.get("/", params={"insurer": "bradesco"}).text
        )
        assert bradesco_values[0] == 0
        assert "de 1" in bradesco_labels[3]

        proposal_values, _ = summary_cards(client.get("/", params={"kind": "PROPOSTA"}).text)
        assert proposal_values[0] == 0

        search_values, _ = summary_cards(client.get("/", params={"q": "Seguradora Demo"}).text)
        assert search_values[0] == 5

        closed_page = client.get("/", params={"status": "REGULARIZADA"})
        closed_values, _ = summary_cards(closed_page.text)
        closed_soup = BeautifulSoup(closed_page.text, "html.parser")
        assert closed_values[0] == 5
        assert not closed_soup.select("tr[id^='pendency-']")
        assert "Pendências abertas" in closed_page.text
