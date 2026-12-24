from __future__ import annotations

from datetime import date

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.application.dto import SEM_PRODUTOR, PendencyFilters
from corretor.infrastructure.persistence.models import (
    InstallmentModel,
    PendencyModel,
    PolicyModel,
)
from corretor.interfaces.web.app import create_app


def test_filtro_por_produtor_no_painel_resumo_e_exportacao(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()

        page = client.get("/", params={"producer": "Beto"})
        assert page.status_code == 200
        soup = BeautifulSoup(page.text, "html.parser")
        assert len(soup.select("tr[id^='pendency-']")) == 3
        producer_select = soup.select_one("select[name='producer']")
        assert producer_select is not None
        selected = producer_select.select_one("option[selected]")
        assert selected is not None and selected.get("value") == "Beto"
        option_values = {option.get("value") for option in producer_select.select("option")}
        assert {"", "Beto", "Cássia"} <= option_values

        total_card = soup.select_one(".cards .card[data-card='open']")
        assert total_card is not None
        assert total_card["data-value"] == "3"

        export_link = soup.select_one("#filter-actions a[data-action='export-csv']")
        assert export_link is not None
        assert "producer=Beto" in export_link["href"]
        assert soup.select_one("#filter-actions a[data-action='clear-filters']") is not None

        csv_response = client.get("/export.csv", params={"producer": "Beto"})
        assert csv_response.status_code == 200
        lines = csv_response.text.removeprefix("\ufeff").splitlines()
        assert len(lines) == 4  # cabeçalho + 3 do produtor Beto
        assert all("Beto" in line for line in lines[1:])

        partial = client.get(
            "/",
            params={"producer": "Cássia"},
            headers={"HX-Request": "true"},
        )
        assert partial.status_code == 200
        partial_soup = BeautifulSoup(partial.text, "html.parser")
        assert len(partial_soup.select("tr[id^='pendency-']")) == 2
        assert (
            "producer=C%C3%A1ssia"
            in partial_soup.select_one("#filter-actions a[data-action='export-csv']")["href"]
        )


def test_filtro_por_produtor_na_planilha_e_exports(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()

        planilha = client.get("/planilha", params={"producer": "Cássia"})
        assert planilha.status_code == 200
        soup = BeautifulSoup(planilha.text, "html.parser")
        rows = soup.select("tbody tr")
        assert len(rows) == 2
        assert all("Cássia" in row.get_text() for row in rows)

        planilha_csv = client.get("/export-planilha.csv", params={"producer": "Beto"})
        assert planilha_csv.status_code == 200
        lines = planilha_csv.text.removeprefix("\ufeff").splitlines()
        assert len(lines) == 4
        assert all("Beto" in line for line in lines[1:])


def test_filtro_sem_produtor(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        with container.session() as store:
            now = container.clock.now()
            insurer = store.get_insurer_by_slug("demo")
            assert insurer is not None
            policy = PolicyModel(
                insurer_id=insurer.id,
                kind="PARCELA",
                policy_number="SEM-PROD-001",
                insured_name="Cliente Sem Produtor",
                branch="AUTO",
                producer="",
            )
            store.session.add(policy)
            store.session.flush()
            installment = InstallmentModel(
                policy_id=policy.id,
                number=1,
                due_date=date(2027, 1, 10),
                amount_cents=10_000,
                first_seen_at=now,
                last_seen_at=now,
                is_active=True,
            )
            installment.pendency = PendencyModel(
                workflow_status="DETECTADA",
                created_at=now,
                updated_at=now,
            )
            store.session.add(installment)
            store.session.commit()

        page = client.get("/", params={"producer": SEM_PRODUTOR})
        assert page.status_code == 200
        soup = BeautifulSoup(page.text, "html.parser")
        rows = soup.select("tr[id^='pendency-']")
        assert len(rows) == 1
        assert "Cliente Sem Produtor" in rows[0].get_text()
        options = soup.select("select[name='producer'] option")
        assert any(option.get("value") == SEM_PRODUTOR for option in options)

        csv_response = client.get("/export.csv", params={"producer": SEM_PRODUTOR})
        lines = csv_response.text.removeprefix("\ufeff").splitlines()
        assert len(lines) == 2
        assert "Cliente Sem Produtor" in lines[1]

        with container.session() as store:
            assert "" in store.list_producers()
            scoped = store.list_pendencies(
                PendencyFilters(producer=SEM_PRODUTOR), container.clock.today()
            )
            assert [item.insured_name for item in scoped] == ["Cliente Sem Produtor"]


def test_list_producers_ordena_sem_duplicar(settings) -> None:
    app = create_app(settings)
    with TestClient(app):
        container = app.state.container
        container.seed_demo()
        with container.session() as store:
            assert store.list_producers() == ["Beto", "Cássia"]
