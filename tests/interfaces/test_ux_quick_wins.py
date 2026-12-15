from __future__ import annotations

from datetime import UTC, datetime

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.application.dto import PendencyFilters
from corretor.domain.enums import WorkflowStatus
from corretor.infrastructure.renewal import RenewalStatus
from corretor.interfaces.web.app import create_app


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
        export = actions.find("a", string="Exportar CSV")
        assert export is not None
        assert "insurer=demo" in export["href"]
        assert "status=ABERTAS" in export["href"]
        assert "Limpar filtros" in actions.get_text()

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
        assert form.get("hx-trigger") == "change"
        assert "Filtrar" not in full.text
        assert "Seguradora" in full.text

        partial = client.get("/planilha?insurer=demo", headers={"HX-Request": "true"})
        assert partial.status_code == 200
        assert "<html" not in partial.text
        partial_soup = BeautifulSoup(partial.text, "html.parser")
        assert partial_soup.select_one("#planilha-content") is None
        actions = partial_soup.select_one("#planilha-filter-actions")
        assert actions is not None
        assert actions.get("hx-swap-oob") == "true"
        export = actions.find("a", string="Exportar planilha")
        assert export is not None
        assert "insurer=demo" in export["href"]
        assert "Limpar filtros" in actions.get_text()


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
        assert "Nenhum resultado para estes filtros" in response.text
        assert "2 seguradoras têm atualização pendente" in response.text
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

        response = client.post(
            f"/pendencies/{target.id}/status",
            data={"workflow_status": WorkflowStatus.REGULARIZADA.value},
        )
        assert response.status_code == 200
        response_soup = BeautifulSoup(response.text, "html.parser")
        toast = response_soup.select_one("#toast-region")
        assert toast is not None
        assert toast.get("hx-swap-oob") == "innerHTML"
        assert "Status alterado para Regularizada." in toast.get_text()
        assert "Desfazer" in toast.get_text()
        undo_button = toast.find("button", attrs={"data-status-row": True})
        assert undo_button is not None
        assert "Desfazer" in undo_button.get_text()
        assert '"undo": "1"' in undo_button["hx-vals"]
        assert WorkflowStatus.DETECTADA.value in undo_button["hx-vals"]

        with container.session() as store:
            detail = store.get_pendency_detail(target.id, container.clock.today())
            assert detail is not None
            assert detail.view.workflow_status is WorkflowStatus.REGULARIZADA

        undo = client.post(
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
        assert "Página não encontrada" in html.text
        assert 'href="/"' in html.text

        pendency = client.get("/pendencies/999999", headers={"Accept": "text/html"})
        assert pendency.status_code == 404
        assert "Página não encontrada" in pendency.text
        assert "Pendência não encontrada" in pendency.text

        api = client.get("/nao-existe")
        assert api.status_code == 404
        assert api.json() == {"detail": "Not Found"}


def test_erro_de_formulario_no_detalhe_aparece_inline_e_preserva_valores(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()
        target = _first_pendency(app)

        response = client.post(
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
        assert "Não foi possível salvar: data da ação inválida." in response.text
        soup = BeautifulSoup(response.text, "html.parser")
        assert soup.select_one("#action")["value"] == "Ligar para o cliente"
        assert "Anotação preservada" in soup.select_one("#notes").get_text()


def test_seguradoras_usa_linguagem_operacional_e_esconde_detalhes_tecnicos(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        dev = client.get("/plugins")
        assert dev.status_code == 200
        soup = BeautifulSoup(dev.text, "html.parser")
        assert "Em homologação" in dev.text
        assert "Demonstração" in dev.text
        assert "read_only" not in dev.text
        assert "Em homologação: coleta manual disponível." in dev.text
        technical = soup.select_one("details.advanced")
        assert technical is not None
        assert "Identificador" in technical.get_text()

    production = settings.model_copy(update={"environment": "production"})
    prod_app = create_app(production)
    with TestClient(prod_app) as client:
        page = client.get("/plugins")
        assert page.status_code == 200
        assert "Seguradora Demo" not in page.text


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
        test_details = [
            details
            for details in soup.select("details.advanced")
            if "Opções de teste" in details.get_text()
        ]
        assert test_details
        assert "Forçar expiração da conexão" in test_details[0].get_text()

        settings.bradesco_state_path.unlink()
        expired = client.get("/sessions")
        assert expired.status_code == 200
        expired_soup = BeautifulSoup(expired.text, "html.parser")
        assert expired_soup.find("form", attrs={"hx-post": "/sessions/bradesco/auto-login"})
