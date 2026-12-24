from __future__ import annotations

from urllib.parse import urlencode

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
    data = kwargs.get("data")
    if isinstance(data, list):
        kwargs.pop("data")
        kwargs["content"] = urlencode(data)
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    return client.post(url, headers=headers, **kwargs)


def _open_pendencies(app) -> list[int]:
    container = app.state.container
    with container.session() as store:
        views = store.list_pendencies(PendencyFilters(status="ABERTAS"), container.clock.today())
    return [view.id for view in views]


def test_bulk_status_altera_selecionadas_preserva_filtros_e_audita(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()
        ids = _open_pendencies(app)
        assert len(ids) >= 2

        response = _post(
            client,
            "/pendencies/bulk-status",
            data=[
                ("pendency_ids", str(ids[0])),
                ("pendency_ids", str(ids[1])),
                ("workflow_status", WorkflowStatus.EM_ANALISE.value),
                ("insurer", "demo"),
                ("status", "ABERTAS"),
                ("producer", "Beto"),
            ],
        )
        assert response.status_code == 200
        soup = BeautifulSoup(response.text, "html.parser")
        assert soup.select_one(".flash[data-flash='success']") is not None
        export_link = soup.select_one("#filter-actions a")
        assert export_link is not None
        assert "insurer=demo" in export_link["href"]
        assert "producer=Beto" in export_link["href"]

        container = app.state.container
        with container.session() as store:
            for pendency_id in ids[:2]:
                detail = store.get_pendency_detail(pendency_id, container.clock.today())
                assert detail is not None
                assert detail.view.workflow_status is WorkflowStatus.EM_ANALISE
                event = detail.events[0]
                assert event.actor == container.settings.operator_name
                assert [(c.field, c.before, c.after) for c in event.changes] == [
                    ("workflow_status", "DETECTADA", "EM_ANALISE")
                ]
            untouched = store.get_pendency_detail(ids[2], container.clock.today())
            assert untouched is not None
            assert untouched.view.workflow_status is WorkflowStatus.DETECTADA


def test_bulk_status_descartar_exige_motivo_e_registra_nota(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()
        ids = _open_pendencies(app)

        without_reason = _post(
            client,
            "/pendencies/bulk-status",
            data=[
                ("pendency_ids", str(ids[0])),
                ("workflow_status", WorkflowStatus.DESCARTADA.value),
            ],
        )
        assert without_reason.status_code == 400
        denied_soup = BeautifulSoup(without_reason.text, "html.parser")
        assert denied_soup.select_one(".flash[data-flash='error']") is not None
        with app.state.container.session() as store:
            detail = store.get_pendency_detail(ids[0], app.state.container.clock.today())
            assert detail is not None
            assert detail.view.workflow_status is WorkflowStatus.DETECTADA

        with_reason = _post(
            client,
            "/pendencies/bulk-status",
            data=[
                ("pendency_ids", str(ids[0])),
                ("workflow_status", WorkflowStatus.DESCARTADA.value),
                ("change_reason", "Duplicada no portal"),
            ],
        )
        assert with_reason.status_code == 200
        with app.state.container.session() as store:
            detail = store.get_pendency_detail(ids[0], app.state.container.clock.today())
            assert detail is not None
            assert detail.view.workflow_status is WorkflowStatus.DESCARTADA
            assert detail.events[0].note == "Duplicada no portal"


def test_bulk_status_valida_selecao_status_e_inexistentes(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()
        ids = _open_pendencies(app)

        empty = _post(
            client,
            "/pendencies/bulk-status",
            data={"workflow_status": WorkflowStatus.AVISADA.value},
        )
        assert empty.status_code == 400
        assert (
            BeautifulSoup(empty.text, "html.parser").select_one(".flash[data-flash='error']")
            is not None
        )

        invalid = _post(
            client,
            "/pendencies/bulk-status",
            data=[
                ("pendency_ids", str(ids[0])),
                ("workflow_status", "INVALIDO"),
            ],
        )
        assert invalid.status_code == 400
        assert (
            BeautifulSoup(invalid.text, "html.parser").select_one(".flash[data-flash='error']")
            is not None
        )

        first = _post(
            client,
            "/pendencies/bulk-status",
            data=[
                ("pendency_ids", str(ids[0])),
                ("workflow_status", WorkflowStatus.EM_ANALISE.value),
            ],
        )
        assert first.status_code == 200
        assert (
            BeautifulSoup(first.text, "html.parser").select_one(".flash[data-flash='success']")
            is not None
        )

        already = _post(
            client,
            "/pendencies/bulk-status",
            data=[
                ("pendency_ids", str(ids[0])),
                ("workflow_status", WorkflowStatus.EM_ANALISE.value),
            ],
        )
        assert already.status_code == 200
        assert (
            BeautifulSoup(already.text, "html.parser").select_one(".flash[data-flash='warning']")
            is not None
        )

        mixed = _post(
            client,
            "/pendencies/bulk-status",
            data=[
                ("pendency_ids", str(ids[0])),
                ("pendency_ids", str(ids[1])),
                ("pendency_ids", "999999"),
                ("workflow_status", WorkflowStatus.EM_ANALISE.value),
            ],
        )
        assert mixed.status_code == 200
        assert (
            BeautifulSoup(mixed.text, "html.parser").select_one(".flash[data-flash='success']")
            is not None
        )

        missing_only = _post(
            client,
            "/pendencies/bulk-status",
            data=[
                ("pendency_ids", "999999"),
                ("workflow_status", WorkflowStatus.EM_ANALISE.value),
            ],
        )
        assert missing_only.status_code == 200
        assert (
            BeautifulSoup(missing_only.text, "html.parser").select_one(".flash[data-flash='error']")
            is not None
        )


def test_bulk_ui_tem_selecao_e_formulario(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()
        page = client.get("/")
        soup = BeautifulSoup(page.text, "html.parser")

        form = soup.select_one("#bulk-form")
        assert form is not None
        assert form.get("hx-post") == "/pendencies/bulk-status"
        assert form.get("hx-target") == "#dashboard-content"
        assert form.get("hx-include") == "#filters"
        assert soup.select_one("#bulk-select-all") is not None
        assert soup.select_one("#bulk-apply").has_attr("disabled")
        boxes = soup.select("input[name='pendency_ids'][form='bulk-form']")
        assert len(boxes) == 5
        assert all(box.get("type") == "checkbox" for box in boxes)
        assert soup.select_one("th.col-select") is not None

        app_js = client.get("/static/app.js")
        assert app_js.status_code == 200
        assert "syncBulkSelection" in app_js.text
        assert "bulk-select-all" in app_js.text
