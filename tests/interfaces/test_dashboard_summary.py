from __future__ import annotations

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.application.dto import PendencyFilters
from corretor.interfaces.web.app import create_app


def summary_cards(html: str) -> dict[str, BeautifulSoup]:
    soup = BeautifulSoup(html, "html.parser")
    return {card["data-card"]: card for card in soup.select(".cards .card[data-card]")}


def test_resumo_reflete_filtros_de_escopo(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()
        with app.state.container.session() as store:
            store.create_insurer("bradesco", "Bradesco Seguros", "bradesco")
            today = app.state.container.clock.today()

            global_summary = store.summary(today)
            demo_summary = store.summary(today, PendencyFilters(insurer_slug="demo"))
            bradesco_summary = store.summary(today, PendencyFilters(insurer_slug="bradesco"))
            proposal_summary = store.summary(today, PendencyFilters(kind="PROPOSTA"))
            closed_status_summary = store.summary(today, PendencyFilters(status="REGULARIZADA"))

            assert global_summary.total_open == 5
            assert demo_summary.total_open == 5
            assert bradesco_summary.total_open == 0
            assert proposal_summary.total_open == 0
            assert closed_status_summary.total_open == 5
            assert global_summary.total_insurers == 2
            assert demo_summary.total_insurers == 1
            assert bradesco_summary.total_insurers == 1

        global_cards = summary_cards(client.get("/").text)
        assert global_cards["open"]["data-value"] == "5"
        assert global_cards["attention"]["data-total-insurers"] == "2"

        demo_cards = summary_cards(client.get("/", params={"insurer": "demo"}).text)
        assert demo_cards["open"]["data-value"] == "5"
        assert demo_cards["attention"]["data-total-insurers"] == "1"

        bradesco_cards = summary_cards(client.get("/", params={"insurer": "bradesco"}).text)
        assert bradesco_cards["open"]["data-value"] == "0"
        assert bradesco_cards["attention"]["data-total-insurers"] == "1"

        proposal_cards = summary_cards(client.get("/", params={"kind": "PROPOSTA"}).text)
        assert proposal_cards["open"]["data-value"] == "0"

        search_cards = summary_cards(client.get("/", params={"q": "Seguradora Demo"}).text)
        assert search_cards["open"]["data-value"] == "5"

        closed_page = client.get("/", params={"status": "REGULARIZADA"})
        closed_cards = summary_cards(closed_page.text)
        closed_soup = BeautifulSoup(closed_page.text, "html.parser")
        assert closed_cards["open"]["data-value"] == "5"
        assert not closed_soup.select("tr[id^='pendency-']")
