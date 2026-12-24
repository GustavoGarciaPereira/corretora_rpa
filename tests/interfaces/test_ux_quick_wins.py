from __future__ import annotations

from datetime import UTC, datetime

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.application.dto import PendencyFilters
from corretor.domain.enums import WorkflowStatus
from corretor.infrastructure.renewal import RenewalStatus
from corretor.interfaces.web.app import create_app


def _post(client, url, **kwargs):
    if "corretor_csrf" not in client.cookies:
        client.get("/health")
    headers = dict(kwargs.pop("headers", None) or {})
    headers.setdefault("X-CSRF-Token", client.cookies.get("corretor_csrf", ""))
    return client.post(url, headers=headers, **kwargs)


def _first_pendency(app):
    container = app.state.container
    with container.session() as store:
        return store.list_pendencies(PendencyFilters(), container.clock.today())[0]


def test_filtro_htmx_atualiza_exportar_csv_e_limpar_filtros(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()

        partial = client.get(
            "/?insurer=demo&status=ABERTAS",
            headers={"HX-Request": "true"},
        )
        assert partial.status_code == 200
        soup = BeautifulSoup(partial.text, "html.parser")
        actions = soup.select_one("#filter-actions")
        assert actions is not None
        assert actions.get("hx-swap-oob") == "true"
        export = actions.select_one("a[data-action='export-csv']")
        assert export is not None
        assert "insurer=demo" in export["href"]
        assert "status=ABERTAS" in export["href"]
        assert actions.select_one("a[data-action='clear-filters']") is not None

    full = client.get("/?insurer=demo&status=ABERTAS")
    full_soup = BeautifulSoup(full.text, "html.parser")
    full_actions = full_soup.select_one("#filter-actions")
    assert full_actions is not None
    assert full_actions.get("hx-swap-oob") is None
    assert len(full_soup.select("#filter-actions")) == 1


def test_planilha_filtra_por_htmx_e_mantem_acoes_sincronizadas(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()

        full = client.get("/planilha")
        assert full.status_code == 200
        soup = BeautifulSoup(full.text, "html.parser")
        form = soup.select_one("#filters")
        assert form is not None
        assert form.get("hx-get") == "/planilha"
        assert form.get("hx-target") == "#planilha-content"
        assert form.get("hx-trigger") == "change from:(#filters select)"
        assert form.select_one("button[type='submit']") is None
        assert form.select_one("select#insurer") is not None

        partial = client.get("/planilha?insurer=demo", headers={"HX-Request": "true"})
        assert partial.status_code == 200
        assert "<html" not in partial.text
        partial_soup = BeautifulSoup(partial.text, "html.parser")
        assert partial_soup.select_one("#planilha-content") is None
        actions = partial_soup.select_one("#planilha-filter-actions")
        assert actions is not None
        assert actions.get("hx-swap-oob") == "true"
        export = actions.select_one("a[data-action='export-planilha']")
        assert export is not None
        assert "insurer=demo" in export["href"]
        assert actions.select_one("a[data-action='clear-filters']") is not None


def test_acoes_do_painel_preservam_filtros_ativos(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        monkeypatch.setattr(container, "collect_all", lambda **kwargs: [])

        collect = _post(
            client,
            "/collect",
            data={"insurer": "demo", "kind": "PROPOSTA", "status": "VENCIDA", "q": "abc"},
        )
        assert collect.status_code == 200
        collect_soup = BeautifulSoup(collect.text, "html.parser")
        actions = collect_soup.select_one("#filter-actions")
        assert actions is not None
        export_href = actions.select_one("a[data-action='export-csv']")["href"]
        assert "insurer=demo" in export_href
        assert "kind=PROPOSTA" in export_href
        assert "status=VENCIDA" in export_href
        assert "q=abc" in export_href
        assert not collect_soup.select("tr[id^='pendency-']")

        overdue = _post(
            client,
            "/mark-overdue",
            data={"insurer": "bradesco", "kind": "", "status": "VENCIDA", "q": "x"},
        )
        assert overdue.status_code == 200
        overdue_soup = BeautifulSoup(overdue.text, "html.parser")
        actions = overdue_soup.select_one("#filter-actions")
        assert actions is not None
        export_href = actions.select_one("a[data-action='export-csv']")["href"]
        assert "insurer=bradesco" in export_href
        assert "status=VENCIDA" in export_href
        assert "q=x" in export_href
        assert not overdue_soup.select("tr[id^='pendency-']")


def test_status_inline_descartada_exige_motivo_e_registra_historico(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        target = _first_pendency(app)

        denied = _post(
            client,
            f"/pendencies/{target.id}/status",
            data={"workflow_status": WorkflowStatus.DESCARTADA.value},
        )
        assert denied.status_code == 400
        with container.session() as store:
            detail = store.get_pendency_detail(target.id, container.clock.today())
            assert detail is not None
            assert detail.view.workflow_status is target.workflow_status

        accepted = _post(
            client,
            f"/pendencies/{target.id}/status",
            data={
                "workflow_status": WorkflowStatus.DESCARTADA.value,
                "change_reason": "Cliente sem interesse",
            },
        )
        assert accepted.status_code == 200
        assert accepted.headers["HX-Trigger-After-Swap"] == "status-changed"
        with container.session() as store:
            detail = store.get_pendency_detail(target.id, container.clock.today())
            assert detail is not None
            assert detail.view.workflow_status is WorkflowStatus.DESCARTADA
            assert detail.events[0].note == "Cliente sem interesse"

        page = client.get("/", params={"status": ""})
        soup = BeautifulSoup(page.text, "html.parser")
        select = soup.select_one(f"#pendency-{target.id} select.status-select")
        assert select is not None
        assert select.get("data-reason-input") == f"reason-{target.id}"
        assert soup.select_one(f"#reason-{target.id}") is not None


def test_busca_vazia_com_seguradora_em_atencao_mostra_filtro_e_aviso_separado(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        with container.session() as store:
            store.create_insurer("sem-coleta", "Seguradora Sem Coleta", "demo")
            store.create_insurer("sem-coleta-2", "Outra Sem Coleta", "demo")

        response = client.get("/", params={"q": "nao-existe"})
        assert response.status_code == 200
        response_soup = BeautifulSoup(response.text, "html.parser")
        empty = response_soup.select_one("tr[data-empty='filtered'][data-attention-count='2']")
        assert empty is not None
        assert "seguradora(s)" not in response.text
        assert "registro(s)" not in response.text


def test_status_inline_tem_rotulo_confirmacao_toast_e_desfazer(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        target = _first_pendency(app)

        home = client.get("/")
        soup = BeautifulSoup(home.text, "html.parser")
        select = soup.select_one(f"#pendency-{target.id} select.status-select")
        assert select is not None
        assert select.get("aria-label") == f"Alterar status de {target.insured_name}"
        closing = select.get("data-closing-statuses", "").split(",")
        assert set(closing) == {"REGULARIZADA", "VENCIDA", "DESCARTADA"}
        assert "{status}" in select.get("data-confirm-closing", "")

        response = _post(
            client,
            f"/pendencies/{target.id}/status",
            data={"workflow_status": WorkflowStatus.REGULARIZADA.value},
        )
        assert response.status_code == 200
        response_soup = BeautifulSoup(response.text, "html.parser")
        toast = response_soup.select_one("#toast-region")
        assert toast is not None
        assert toast.get("hx-swap-oob") == "innerHTML"
        undo_button = toast.find("button", attrs={"data-status-row": True})
        assert undo_button is not None
        assert '"undo": "1"' in undo_button["hx-vals"]
        assert WorkflowStatus.DETECTADA.value in undo_button["hx-vals"]

        with container.session() as store:
            detail = store.get_pendency_detail(target.id, container.clock.today())
            assert detail is not None
            assert detail.view.workflow_status is WorkflowStatus.REGULARIZADA

        undo = _post(
            client,
            f"/pendencies/{target.id}/status",
            data={
                "workflow_status": WorkflowStatus.DETECTADA.value,
                "undo": "1",
            },
        )
        assert undo.status_code == 200
        undo_soup = BeautifulSoup(undo.text, "html.parser")
        cleared = undo_soup.select_one("#toast-region")
        assert cleared is not None
        assert cleared.get("hx-swap-oob") == "innerHTML"
        assert not cleared.get_text(strip=True)
        with container.session() as store:
            detail = store.get_pendency_detail(target.id, container.clock.today())
            assert detail is not None
            assert detail.view.workflow_status is WorkflowStatus.DETECTADA


def test_404_amigavel_para_navegacao_html_mantem_json_para_api(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        html = client.get("/nao-existe", headers={"Accept": "text/html"})
        assert html.status_code == 404
        assert html.headers["content-type"].startswith("text/html")
        html_soup = BeautifulSoup(html.text, "html.parser")
        assert html_soup.select_one(".not-found") is not None
        assert html_soup.select_one("a[href='/']") is not None

        pendency = client.get("/pendencies/999999", headers={"Accept": "text/html"})
        assert pendency.status_code == 404
        pendency_soup = BeautifulSoup(pendency.text, "html.parser")
        assert pendency_soup.select_one(".not-found") is not None

        api = client.get("/nao-existe")
        assert api.status_code == 404
        assert api.json() == {"detail": "Not Found"}


def test_erro_de_formulario_no_detalhe_aparece_inline_e_preserva_valores(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()
        target = _first_pendency(app)

        response = _post(
            client,
            f"/pendencies/{target.id}",
            data={
                "workflow_status": WorkflowStatus.EM_ANALISE.value,
                "action": "Ligar para o cliente",
                "action_date": "31/12/2026",
                "notes": "Anotação preservada",
            },
        )

        assert response.status_code == 400
        assert "text/html" in response.headers["content-type"]
        soup = BeautifulSoup(response.text, "html.parser")
        assert soup.select_one(".flash[data-form-error]") is not None
        assert soup.select_one("#action")["value"] == "Ligar para o cliente"
        assert "Anotação preservada" in soup.select_one("#notes").get_text()


def test_seguradoras_usa_linguagem_operacional_e_esconde_detalhes_tecnicos(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        dev = client.get("/plugins")
        assert dev.status_code == 200
        soup = BeautifulSoup(dev.text, "html.parser")
        assert soup.select_one("[data-plugin-card='demo']") is not None
        assert soup.select_one("[data-plugin-card='demo'][data-plugin-status='ready']") is not None
        assert soup.select_one("[data-plugin-status='discovery']") is None
        assert "read_only" not in dev.text
        technical = soup.select_one("[data-plugin-card='demo'] [data-testid='technical-details']")
        assert technical is not None
        assert "demo" in technical.get_text()
        assert "0.1.0" in technical.get_text()

    production = settings.model_copy(update={"environment": "production"})
    prod_app = create_app(production)
    with TestClient(prod_app) as client:
        with prod_app.state.container.session() as store:
            store.create_insurer("demo", "Seguradora Demo", "demo")
        page = client.get("/plugins")
        assert page.status_code == 200
        assert "Seguradora Demo" not in page.text
        assert "sem integração" not in page.text


def test_conexoes_esconde_teste_em_avancado_e_so_destaca_login_quando_necessario(
    settings, monkeypatch
) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        with container.session() as store:
            insurer = store.create_insurer("bradesco", "Bradesco Seguros", "bradesco")
            store.set_insurer_run_times(insurer.id, datetime.now(UTC), datetime.now(UTC))
        settings.bradesco_state_path.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(container.renewal, "auto_available", lambda: True)
        monkeypatch.setattr(
            container.renewal,
            "status",
            lambda: RenewalStatus("idle", "pronto para abrir o navegador"),
        )

        healthy = client.get("/sessions")
        assert healthy.status_code == 200
        soup = BeautifulSoup(healthy.text, "html.parser")
        assert soup.find("form", attrs={"action": "/sessions/bradesco/auto-login"}) is None
        test_details = soup.select_one("[data-testid='test-options']")
        assert test_details is not None
        assert test_details.select_one("form[action='/sessions/bradesco/expire']") is not None

        settings.bradesco_state_path.unlink()
        expired = client.get("/sessions")
        assert expired.status_code == 200
        expired_soup = BeautifulSoup(expired.text, "html.parser")
        assert expired_soup.find("form", attrs={"hx-post": "/sessions/bradesco/auto-login"})
