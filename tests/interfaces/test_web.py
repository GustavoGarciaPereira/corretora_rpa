from __future__ import annotations

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.application.dto import CollectionOutcome, PendencyFilters
from corretor.domain.enums import InsurerState, RunStatus, WorkflowStatus
from corretor.domain.errors import CollectionInProgressError, NotFoundError
from corretor.interfaces.web.app import create_app


def _soup(text: str) -> BeautifulSoup:
    return BeautifulSoup(text, "html.parser")


def _post(client, url, **kwargs):
    if "corretor_csrf" not in client.cookies:
        client.get("/health")
    headers = dict(kwargs.pop("headers", None) or {})
    headers.setdefault("X-CSRF-Token", client.cookies.get("corretor_csrf", ""))
    return client.post(url, headers=headers, **kwargs)


def test_painel_coleta_e_workflow(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()
        with app.state.container.session() as store:
            store.create_insurer("bradesco", "Bradesco Seguros", "bradesco")

        home = client.get("/")
        assert home.status_code == 200
        home_soup = _soup(home.text)
        assert home_soup.select_one("#dashboard-content") is not None
        assert home_soup.select_one(".pill[data-insurer-slug='demo']") is not None

        partial = client.get("/dashboard?status=ABERTAS")
        assert partial.status_code == 200
        assert _soup(partial.text).select_one("[data-testid='pendencies-panel']") is not None

        plugins = client.get("/plugins")
        assert plugins.status_code == 200
        plugins_soup = _soup(plugins.text)
        assert plugins_soup.select_one("[data-plugin-card='demo']") is not None
        assert plugins_soup.select_one("[data-plugin-card='bradesco']") is not None

        runs = client.get("/runs")
        assert runs.status_code == 200
        assert _soup(runs.text).select_one("#runs-content") is not None

        sessions = client.get("/sessions")
        assert sessions.status_code == 200
        sessions_soup = _soup(sessions.text)
        assert sessions_soup.select_one("[data-session-card='bradesco']") is not None
        assert sessions_soup.select_one("form[hx-post='/sessions/bradesco/renew']") is not None

        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["database"] is True

        health_alias = client.get("/health")
        assert health_alias.status_code == 200
        assert health_alias.json()["database"] is True

        collect = _post(client, "/collect")
        assert collect.status_code == 200
        collect_soup = _soup(collect.text)
        assert collect_soup.select_one(".flash[data-flash]") is not None

        container = app.state.container
        with container.session() as store:
            views = store.list_pendencies(PendencyFilters(), container.clock.today())
            pendency_id = views[0].id

        status_response = _post(
            client,
            f"/pendencies/{pendency_id}/status",
            data={"workflow_status": WorkflowStatus.EM_ANALISE.value},
        )
        assert status_response.status_code == 200
        with container.session() as store:
            detail = store.get_pendency_detail(pendency_id, container.clock.today())
            assert detail is not None
            assert detail.view.workflow_status is WorkflowStatus.EM_ANALISE

        update = _post(
            client,
            f"/pendencies/{pendency_id}",
            data={
                "workflow_status": WorkflowStatus.AVISADA.value,
                "action": "Enviar parcelas até dia 25",
                "new_due_date": "2026-12-10",
                "deadline": "2026-12-05",
                "assigned_to": "Beto",
                "notes": "Cliente avisado",
            },
            follow_redirects=False,
        )
        assert update.status_code == 303

        detail_page = client.get(f"/pendencies/{pendency_id}?saved=1")
        assert detail_page.status_code == 200
        assert _soup(detail_page.text).select_one("[data-notice='saved']") is not None

        csv_response = client.get("/export.csv")
        assert csv_response.status_code == 200
        assert "text/csv" in csv_response.headers["content-type"]
        assert "Seguradora" in csv_response.text

        planilha = client.get("/planilha")
        assert planilha.status_code == 200
        planilha_soup = _soup(planilha.text)
        assert planilha_soup.select_one("[data-testid='planilha-panel']") is not None
        assert (
            planilha_soup.select_one(".planilha-table tbody .badge.planilha-pendente") is not None
        )

        planilha_csv = client.get("/export-planilha.csv")
        assert planilha_csv.status_code == 200
        assert "DATA AÇÃO" in planilha_csv.text
        assert "PENDENTE" in planilha_csv.text

        assert client.get("/pendencies/999999").status_code == 404


def test_renovacao_mostra_status_de_espera(settings, monkeypatch) -> None:
    from corretor.infrastructure.renewal import RenewalStatus

    app = create_app(settings)
    with TestClient(app) as client:
        monkeypatch.setattr(
            app.state.container.renewal,
            "start",
            lambda: RenewalStatus("running", "navegador aberto"),
        )
        monkeypatch.setattr(
            app.state.container.renewal,
            "status",
            lambda: RenewalStatus("running", "navegador aberto"),
        )
        response = _post(client, "/sessions/bradesco/renew")
        assert response.status_code == 200
        renewal_soup = _soup(response.text)
        renewal = renewal_soup.select_one("#renewal-status")
        assert renewal is not None
        assert renewal["data-renewal-status"] == "running"


def test_forcar_expiracao_remove_sessao_salva(settings) -> None:
    app = create_app(settings)
    settings.bradesco_state_path.write_text("{}", encoding="utf-8")

    with TestClient(app) as client:
        with app.state.container.session() as store:
            store.create_insurer("bradesco", "Bradesco Seguros", "bradesco")
        app.state.container.renewal.result_path.write_text("{}", encoding="utf-8")

        response = _post(client, "/sessions/bradesco/expire", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/sessions?expired=1"
        assert not settings.bradesco_state_path.exists()
        assert not app.state.container.renewal.result_path.exists()

        page = client.get("/sessions?expired=1")
        assert page.status_code == 200
        page_soup = _soup(page.text)
        assert page_soup.select_one("[data-notice='expired']") is not None
        bradesco = page_soup.select_one("[data-session-card='bradesco']")
        assert bradesco is not None
        assert bradesco["data-state-exists"] == "false"
        assert page_soup.select_one("#renewal-status[data-renewal-status='idle']") is not None


def test_modal_de_sessao_expirada(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()

        monkeypatch.setattr(
            app.state.container,
            "collect_all",
            lambda **kwargs: [
                CollectionOutcome(
                    insurer_slug="bradesco",
                    insurer_name="Bradesco Seguros",
                    status=RunStatus.NEEDS_ATTENTION,
                    error="sessão do Bradesco expirada",
                )
            ],
        )
        response = _post(client, "/collect")
        assert response.status_code == 200
        response_soup = _soup(response.text)
        assert response_soup.select_one(".flash[data-flash='warning']") is not None
        assert "modal-overlay" not in response.text
        assert "sessão do Bradesco expirada" not in response.text


def test_painel_exibe_erro_completo_e_persistente(settings, monkeypatch) -> None:
    from corretor.domain.errors import AdapterError

    long_error = (
        "Timeout de 60000ms aguardando a tabela de parcelas na pagina do portal; "
        "verifique VPN, sessao do portal e possivel mudanca de layout"
    )

    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()

        class BrokenAdapter:
            def fetch_pending(self):
                raise AdapterError(long_error)

        monkeypatch.setattr(container.plugins, "get", lambda slug: BrokenAdapter())

        collected = _post(client, "/collect")
        assert collected.status_code == 200
        collected_soup = _soup(collected.text)
        error_panel = collected_soup.select_one("[data-testid='error-panel'][data-error-count='1']")
        assert error_panel is not None
        assert error_panel.select_one(f"[data-state='{InsurerState.FAILED.value}']") is not None
        assert long_error not in collected.text

        home = client.get("/")
        assert home.status_code == 200
        home_soup = _soup(home.text)
        assert home_soup.select_one("[data-testid='error-panel']") is not None
        assert home_soup.select_one(f"[data-state='{InsurerState.FAILED.value}']") is not None
        assert long_error not in home.text
        assert home_soup.select_one("a[href='/runs']") is not None

        runs = client.get("/runs")
        assert runs.status_code == 200
        assert long_error in runs.text

        sessions = client.get("/sessions")
        assert sessions.status_code == 200
        assert long_error in sessions.text


def test_card_e_painel_compartilham_o_mesmo_estado(settings, monkeypatch) -> None:
    from corretor.domain.errors import AdapterError

    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        with container.session() as store:
            store.create_insurer("sem-coleta", "Seguradora Sem Coleta", "demo")

        class BrokenAdapter:
            def fetch_pending(self):
                raise AdapterError("portal indisponível")

        monkeypatch.setattr(container.plugins, "get", lambda slug: BrokenAdapter())
        collected = _post(client, "/collect/demo")
        assert collected.status_code == 200

        home = client.get("/")
        assert home.status_code == 200
        home_soup = _soup(home.text)
        attention_card = home_soup.select_one("[data-card='attention']")
        assert attention_card is not None
        assert attention_card["data-total-insurers"] == "2"
        assert attention_card["data-value"] == "2"
        assert attention_card["data-failed"] == "1"
        assert attention_card["data-never"] == "1"
        assert len(home_soup.select("article.error-item")) == 2
        assert home_soup.select_one(".pill[data-insurer-slug='sem-coleta']") is not None


def test_filtro_padrao_mostra_abertas_e_permite_historico(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        with container.session() as store:
            target = store.list_pendencies(PendencyFilters(), container.clock.today())[0]
            container.pendency_service(store).update_status(target.id, WorkflowStatus.REGULARIZADA)

        home = client.get("/")
        assert home.status_code == 200
        home_soup = _soup(home.text)
        panel = home_soup.select_one("[data-testid='pendencies-panel']")
        assert panel is not None and panel["data-count"] == "4"
        assert home_soup.select_one("a[href='/?insurer=demo']") is not None
        assert home_soup.select_one("a[data-action='clear-filters']") is None

        closed = client.get("/?status=REGULARIZADA")
        assert closed.status_code == 200
        closed_soup = _soup(closed.text)
        closed_panel = closed_soup.select_one("[data-testid='pendencies-panel']")
        assert closed_panel is not None and closed_panel["data-count"] == "1"
        assert closed_soup.select_one("a[data-action='clear-filters']") is not None

        everything = client.get("/?status=")
        everything_panel = _soup(everything.text).select_one("[data-testid='pendencies-panel']")
        assert everything_panel is not None and everything_panel["data-count"] == "5"


def test_filtro_htmx_atualiza_url_e_recarrega_pagina_completa(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()

        full = client.get("/?status=ABERTAS")
        assert full.status_code == 200
        assert "<html" in full.text

        partial = client.get("/?status=ABERTAS", headers={"HX-Request": "true"})
        assert partial.status_code == 200
        assert "<html" not in partial.text
        assert _soup(partial.text).select_one("[data-testid='pendencies-panel']") is not None


def test_coletar_uma_seguradora(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()

        response = _post(client, "/collect/demo")
        assert response.status_code == 200
        assert _soup(response.text).select_one(".flash[data-flash='success']") is not None

        missing = _post(client, "/collect/inexistente")
        assert missing.status_code == 404


def test_pagina_seguradoras_permite_coleta_manual(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        page = client.get("/plugins")
        assert page.status_code == 200
        page_soup = _soup(page.text)
        assert page_soup.select_one("form[action='/plugins/bradesco/collect']") is not None
        assert page_soup.select_one("form[action='/plugins/demo/collect']") is not None
        assert page_soup.select_one("[data-plugin-card='bradesco'][data-plugin-status]") is not None
        assert page_soup.select_one("[data-plugin-card='demo']") is not None


def test_coleta_manual_pela_pagina_seguradoras(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        monkeypatch.setattr(
            container,
            "collect",
            lambda slug, **kwargs: CollectionOutcome(
                insurer_slug=slug,
                insurer_name="Bradesco Seguros",
                status=RunStatus.SUCCESS,
                items_found=2,
            ),
        )

        response = _post(client, "/plugins/bradesco/collect", follow_redirects=False)

        assert response.status_code == 303
        assert response.headers["location"].startswith("/plugins?")
        page = client.get(response.headers["location"])
        assert _soup(page.text).select_one(".flash[data-flash='success']") is not None


def test_coleta_manual_de_plugin_nao_bloqueia_por_renovacao(settings, monkeypatch) -> None:
    from corretor.infrastructure.renewal import RenewalStatus

    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        monkeypatch.setattr(
            container.renewal,
            "status",
            lambda: RenewalStatus("running", "entrando no portal"),
        )
        calls = {}

        def fake_collect(slug, **kwargs):
            calls.update(kwargs)
            return CollectionOutcome(
                insurer_slug=slug,
                insurer_name="Bradesco Seguros",
                status=RunStatus.NEEDS_ATTENTION,
                renewal_started=True,
            )

        monkeypatch.setattr(container, "collect", fake_collect)
        response = _post(client, "/plugins/bradesco/collect", follow_redirects=False)

        assert response.status_code == 303
        assert calls == {"auto_renew": True, "wait_for_renewal": False, "origin": "web"}
        page = client.get(response.headers["location"])
        page_soup = _soup(page.text)
        watch = page_soup.select_one("#renewal-watch-bradesco")
        assert watch is not None
        assert watch["data-renewal-status"] == "running"
        assert watch.get("hx-get") == "/renewal/bradesco/status?mode=plugins"


def test_coleta_manual_de_plugin_em_andamento_mostra_aviso(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container

        def raise_busy(slug, **kwargs):
            raise CollectionInProgressError(f"coleta já em andamento: {slug}")

        monkeypatch.setattr(container, "collect", raise_busy)
        response = _post(client, "/plugins/demo/collect", follow_redirects=False)

        assert response.status_code == 303
        page = client.get(response.headers["location"])
        assert _soup(page.text).select_one(".flash[data-flash='warning']") is not None


def test_coleta_de_uma_seguradora_em_andamento_mostra_aviso(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container

        def raise_busy(slug, **kwargs):
            raise CollectionInProgressError(f"coleta já em andamento: {slug}")

        monkeypatch.setattr(container, "collect", raise_busy)
        response = _post(client, "/collect/demo")

        assert response.status_code == 200
        assert _soup(response.text).select_one(".flash[data-flash='warning']") is not None


def test_coleta_manual_de_plugin_inexistente_retorna_404(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container

        def raise_not_found(slug, **kwargs):
            raise NotFoundError(f"plugin não encontrado: {slug}")

        monkeypatch.setattr(container, "collect", raise_not_found)
        assert _post(client, "/plugins/inexistente/collect").status_code == 404


def test_painel_sem_plugin_ready_orienta_seguradoras(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = _post(client, "/collect")
        assert response.status_code == 200
        response_soup = _soup(response.text)
        flash = response_soup.select_one(".flash[data-flash='warning']")
        assert flash is not None
        assert "Seguradoras" in flash.get_text()


def test_health_distingue_partial_de_failed(settings, monkeypatch) -> None:
    from corretor.domain.entities import AdapterFetchResult, AdapterManifest
    from corretor.domain.enums import PendencyKind

    class PartialAdapter:
        manifest = AdapterManifest(slug="demo", name="Demo", version="0.1.0")

        def fetch_pending(self):
            return []

        def fetch_pending_report(self) -> AdapterFetchResult:
            return AdapterFetchResult(
                items=(),
                completed_kinds=frozenset({PendencyKind.PROPOSTA}),
                errors=("propostas pendentes: timeout",),
            )

    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        with container.session() as store:
            store.create_insurer("demo", "Seguradora Demo", "demo")

        monkeypatch.setattr(container.plugins, "get", lambda slug: PartialAdapter())
        assert _post(client, "/collect/demo").status_code == 200

        health = client.get("/healthz").json()
        assert health["partial_insurers"] == ["demo"]
        assert health["failed_insurers"] == []


def test_collect_mostra_coleta_parcial(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container

        monkeypatch.setattr(
            container,
            "collect_all",
            lambda **kwargs: [
                CollectionOutcome(
                    insurer_slug="bradesco",
                    insurer_name="Bradesco Seguros",
                    status=RunStatus.PARTIAL,
                    error="parcelas em atraso: timeout",
                )
            ],
        )
        response = _post(client, "/collect")

        assert response.status_code == 200
        response_soup = _soup(response.text)
        assert response_soup.select_one(".flash[data-flash='warning']") is not None


def test_collect_de_uma_seguradora_mostra_parcial(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container

        monkeypatch.setattr(
            container,
            "collect",
            lambda slug, **kwargs: CollectionOutcome(
                insurer_slug=slug,
                insurer_name="Bradesco Seguros",
                status=RunStatus.PARTIAL,
                error="parcelas em atraso: timeout",
            ),
        )
        response = _post(client, "/collect/bradesco")

        assert response.status_code == 200
        response_soup = _soup(response.text)
        assert response_soup.select_one(".flash[data-flash='warning']") is not None


def test_collect_nao_bloqueia_e_mostra_renovacao(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        calls = {}

        def fake_collect_all(**kwargs):
            calls.update(kwargs)
            return [
                CollectionOutcome(
                    insurer_slug="bradesco",
                    insurer_name="Bradesco Seguros",
                    status=RunStatus.NEEDS_ATTENTION,
                    error="sessão expirada",
                    renewal_started=True,
                )
            ]

        monkeypatch.setattr(container, "collect_all", fake_collect_all)
        response = _post(client, "/collect")

        assert response.status_code == 200
        assert calls == {"auto_renew": True, "wait_for_renewal": False, "origin": "web"}
        response_soup = _soup(response.text)
        watch = response_soup.select_one("#renewal-watch-bradesco")
        assert watch is not None
        assert watch["data-renewal-status"] == "running"
        assert watch.get("hx-get") == "/renewal/bradesco/status"
        assert "modal-overlay" not in response.text


def test_watcher_de_renovacao_consulta_e_dispara_coleta(settings, monkeypatch) -> None:
    from corretor.infrastructure.renewal import RenewalStatus

    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container

        monkeypatch.setattr(
            container.renewal,
            "status",
            lambda: RenewalStatus("running", "entrando no portal"),
        )
        running = client.get("/renewal/bradesco/status")
        assert running.status_code == 200
        running_soup = _soup(running.text)
        running_watch = running_soup.select_one("#renewal-watch-bradesco")
        assert running_watch is not None
        assert running_watch["data-renewal-status"] == "running"
        assert running_watch.get("hx-trigger") == "every 2s"

        monkeypatch.setattr(
            container.renewal,
            "status",
            lambda: RenewalStatus("success", "sessão salva"),
        )
        success = client.get("/renewal/bradesco/status")
        assert success.status_code == 200
        success_watch = _soup(success.text).select_one("#renewal-watch-bradesco")
        assert success_watch is not None
        assert success_watch["data-renewal-status"] == "success"
        assert success_watch.get("hx-post") == "/collect/bradesco?auto_renew=false"
        assert success_watch.get("hx-trigger") == "load"

        monkeypatch.setattr(
            container.renewal,
            "status",
            lambda: RenewalStatus("error", "tempo esgotado"),
        )
        failed = client.get("/renewal/bradesco/status")
        assert failed.status_code == 200
        failed_watch = _soup(failed.text).select_one("#renewal-watch-bradesco")
        assert failed_watch is not None
        assert failed_watch["data-renewal-status"] == "error"
        assert failed_watch.select_one("a[href='/sessions']") is not None

        assert client.get("/renewal/outro/status").status_code == 404


def test_dashboard_mostra_renovacao_em_andamento_apos_refresh(settings, monkeypatch) -> None:
    from corretor.infrastructure.renewal import RenewalStatus

    app = create_app(settings)
    with TestClient(app) as client:
        monkeypatch.setattr(
            app.state.container.renewal,
            "status",
            lambda: RenewalStatus("running", "entrando no portal"),
        )

        home = client.get("/")
        assert home.status_code == 200
        assert 'hx-get="/renewal/bradesco/status"' in home.text

        partial = client.get("/?status=ABERTAS", headers={"HX-Request": "true"})
        assert partial.status_code == 200
        assert 'hx-get="/renewal/bradesco/status"' in partial.text


def test_retry_da_renovacao_nao_dispara_nova_renovacao(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        calls = {}

        def fake_collect(slug, **kwargs):
            calls.update(kwargs)
            return CollectionOutcome(
                insurer_slug=slug,
                insurer_name="Bradesco Seguros",
                status=RunStatus.SUCCESS,
                items_found=1,
            )

        monkeypatch.setattr(container, "collect", fake_collect)
        response = _post(client, "/collect/bradesco?auto_renew=false")

        assert response.status_code == 200
        assert calls == {"auto_renew": False, "wait_for_renewal": False, "origin": "web"}
        assert _soup(response.text).select_one(".flash[data-flash='success']") is not None


def test_favicon_e_log_de_duracao(settings, caplog) -> None:
    import logging

    caplog.set_level(logging.INFO, logger="corretor.interfaces.web.app")
    app = create_app(settings)
    with TestClient(app) as client:
        favicon = client.get("/static/favicon.svg")
        assert favicon.status_code == 200
        assert "image/svg+xml" in favicon.headers["content-type"]

        home = client.get("/")
        assert home.status_code == 200
        assert "favicon.svg" in home.text

    messages = [record.getMessage() for record in caplog.records]
    assert any("GET / -> 200 em " in message for message in messages)


def test_status_inexistente_retorna_404(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        status = _post(
            client,
            "/pendencies/999999/status",
            data={"workflow_status": WorkflowStatus.DETECTADA.value},
        )
        assert status.status_code == 404

        detail = _post(
            client,
            "/pendencies/999999",
            data={"workflow_status": WorkflowStatus.DETECTADA.value},
        )
        assert detail.status_code == 404


def test_filtro_precisa_de_acao_inclui_abertas_e_vencidas(settings) -> None:
    app = create_app(settings)

    with TestClient(app) as client:
        app.state.container.seed_demo()
        with app.state.container.session() as store:
            views = store.list_pendencies(
                PendencyFilters(status="ABERTAS"),
                app.state.container.clock.today(),
            )
            target = views[0]

        response = _post(
            client,
            f"/pendencies/{target.id}",
            data={"workflow_status": WorkflowStatus.VENCIDA.value},
            follow_redirects=False,
        )
        assert response.status_code == 303

        acao = client.get("/?status=ACAO")
        assert acao.status_code == 200
        assert f'id="pendency-{target.id}"' in acao.text

        abertas = client.get("/?status=ABERTAS")
        assert f'id="pendency-{target.id}"' not in abertas.text

        vencidas = client.get("/?status=VENCIDAS")
        assert f'id="pendency-{target.id}"' in vencidas.text

        summary_soup = _soup(client.get("/").text)
        overdue_card = summary_soup.select_one("[data-card='overdue']")
        assert overdue_card is not None
        assert overdue_card["data-value"] == "5"


def test_health_expoe_scheduler_fila_e_plugins(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()

        health = client.get("/health").json()

        assert health["scheduler"]["enabled"] is False
        assert health["scheduler"]["running"] is False
        assert health["collection"]["running"] is False
        assert health["collection"]["queued"] == 0
        assert health["collection"]["timeout_s"] == settings.collection_timeout_s
        assert "scheduler_disabled" in health["warnings"]
        assert "Seguradora Demo" in health["plugins"]["ready"]
        assert health["renewals_running"] == []


def test_dashboard_avisa_vencidas_quando_fila_aberta_esta_vazia(settings) -> None:
    from corretor.application.dto import PendencyFilters
    from corretor.domain.enums import WorkflowStatus

    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()
        with container.session() as store:
            views = store.list_pendencies(PendencyFilters(), container.clock.today())
            service = container.pendency_service(store)
            for view in views:
                service.update_status(view.id, WorkflowStatus.VENCIDA, note="teste")

        home = client.get("/")
        assert home.status_code == 200
        home_soup = _soup(home.text)
        overdue_cta = home_soup.select_one("[data-notice='overdue-cta']")
        assert overdue_cta is not None
        cta_link = overdue_cta.select_one("a")
        assert cta_link is not None
        assert "status=ACAO" in cta_link["href"]

        action = client.get("/", params={"status": "ACAO"})
        assert action.status_code == 200
        assert _soup(action.text).select_one("[data-notice='overdue-cta']") is None


def test_plugins_mostra_estado_da_coleta_automatica(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/plugins")

        assert response.status_code == 200
        soup = _soup(response.text)
        auto = soup.select_one("#auto-collection")
        assert auto is not None
        assert auto["data-scheduler"] == "disabled"
        assert auto["data-ready"] == "Allianz Seguros,Bradesco Seguros,Seguradora Demo"
