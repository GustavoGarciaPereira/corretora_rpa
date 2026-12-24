from __future__ import annotations

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.application.dto import PendencyFilters
from corretor.domain.enums import WorkflowStatus
from corretor.interfaces.web.app import create_app


def _post(client, url, **kwargs):
    if "corretor_csrf" not in client.cookies:
        client.get("/health")
    headers = dict(kwargs.pop("headers", None) or {})
    headers.setdefault("X-CSRF-Token", client.cookies.get("corretor_csrf", ""))
    return client.post(url, headers=headers, **kwargs)


def _target(app):
    container = app.state.container
    with container.session() as store:
        return store.list_pendencies(PendencyFilters(), container.clock.today())[0]


def test_detalhe_mostra_campos_preenchidos_e_agrupa_vazios_e_tecnicos(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()
        target = _target(app)

        response = client.get(f"/pendencies/{target.id}")
        assert response.status_code == 200
        soup = BeautifulSoup(response.text, "html.parser")
        main_list = soup.select_one(".detail-grid .panel .panel-body > .detail-list")
        assert main_list is not None
        assert main_list.select_one("[data-field='kind']") is not None
        assert main_list.select_one("[data-field='external_id']") is None

        empty_fields = soup.select_one("details.empty-fields")
        assert empty_fields is not None
        assert empty_fields.select_one("[data-field='payment_method']") is not None

        technical = soup.select_one("details.technical-details")
        assert technical is not None
        assert technical.select_one("[data-field='external_id']") is not None

        assert soup.select_one("#status-help") is not None
        assert soup.select_one("#change_reason") is not None
        assert soup.select_one("#pendency-form").get("data-dirty-check") is not None
        assert soup.select_one("#unsaved-warning").has_attr("hidden")
        assert soup.select_one(".sticky-save") is not None


def test_descartar_exige_motivo_e_registra_no_historico(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        target = _target(app)
        original_status = target.workflow_status

        without_reason = _post(
            client,
            f"/pendencies/{target.id}",
            data={
                "workflow_status": WorkflowStatus.DESCARTADA.value,
                "action": "Ligar depois",
                "change_reason": "   ",
            },
        )
        assert without_reason.status_code == 400
        error_soup = BeautifulSoup(without_reason.text, "html.parser")
        assert error_soup.select_one(".flash[data-form-error]") is not None
        assert error_soup.select_one("#action")["value"] == "Ligar depois"
        with container.session() as store:
            detail = store.get_pendency_detail(target.id, container.clock.today())
            assert detail is not None
            assert detail.view.workflow_status is original_status

        with_reason = _post(
            client,
            f"/pendencies/{target.id}",
            data={
                "workflow_status": WorkflowStatus.DESCARTADA.value,
                "change_reason": "Cliente sem interesse na renovação",
            },
            follow_redirects=False,
        )
        assert with_reason.status_code == 303
        assert with_reason.headers["location"] == f"/pendencies/{target.id}?saved=1"
        with container.session() as store:
            detail = store.get_pendency_detail(target.id, container.clock.today())
            assert detail is not None
            assert detail.view.workflow_status is WorkflowStatus.DESCARTADA
            assert detail.events[0].note == "Cliente sem interesse na renovação"

        page = client.get(f"/pendencies/{target.id}?saved=1")
        assert page.status_code == 200
        page_soup = BeautifulSoup(page.text, "html.parser")
        assert page_soup.select_one("[data-event-note]").get_text(strip=True) == (
            "Cliente sem interesse na renovação"
        )
        assert page_soup.select_one("[data-actor='Operador local']") is not None
        status_event = page_soup.select_one(
            "[data-from-status='DETECTADA'][data-to-status='DESCARTADA']"
        )
        assert status_event is not None
        assert status_event.select_one("[data-change-field='workflow_status']") is not None
