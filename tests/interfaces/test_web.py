from __future__ import annotations

from fastapi.testclient import TestClient

from corretor.application.dto import CollectionOutcome, PendencyFilters
from corretor.domain.enums import RunStatus, WorkflowStatus
from corretor.domain.errors import CollectionInProgressError, NotFoundError
from corretor.interfaces.web.app import create_app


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
        assert "Parcelas pendentes" in home.text
        assert "Seguradora Demo" in home.text

        partial = client.get("/dashboard?status=ABERTAS")
        assert partial.status_code == 200
        assert "Pendências" in partial.text

        plugins = client.get("/plugins")
        assert plugins.status_code == 200
        assert "Seguradora Demo" in plugins.text
        assert "Bradesco Seguros" in plugins.text

        runs = client.get("/runs")
        assert runs.status_code == 200
        assert "Coletas" in runs.text

        sessions = client.get("/sessions")
        assert sessions.status_code == 200
        assert "Conexões" in sessions.text
        assert "Seguradora Demo" in sessions.text
        assert "Renovar manualmente" in sessions.text

        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["database"] is True

        health_alias = client.get("/health")
        assert health_alias.status_code == 200
        assert health_alias.json()["database"] is True

        collect = _post(client, "/collect")
        assert collect.status_code == 200
        assert "Coleta concluída" in collect.text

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
        assert "Cliente avisado" in detail_page.text

        csv_response = client.get("/export.csv")
        assert csv_response.status_code == 200
        assert "text/csv" in csv_response.headers["content-type"]
        assert "Seguradora" in csv_response.text

        planilha = client.get("/planilha")
        assert planilha.status_code == 200
        assert "Controle de parcelas pendentes" in planilha.text
        assert "PENDENTE" in planilha.text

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
        assert "Renovação em andamento" in response.text
        assert "Aguardando login" in response.text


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
        assert "Conexão forçada a expirar" in page.text
        assert "não encontrada" in page.text
        assert "expirada" in page.text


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
        assert "A conexão com Bradesco Seguros precisa ser renovada." in response.text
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
        assert "Atualizações pendentes" in collected.text
        assert "Não atualizada" in collected.text
        assert long_error not in collected.text

        home = client.get("/")
        assert home.status_code == 200
        assert "Atualizações pendentes" in home.text
        assert "Não atualizada" in home.text
        assert long_error not in home.text
        assert 'href="/runs"' in home.text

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
        assert "Seguradoras com pendência · de 2" in home.text
        assert home.text.count('class="error-item"') == 2
        assert "1 com pendência" in home.text
        assert "1 sem atualização" in home.text
        assert "Seguradora Sem Coleta" in home.text
        assert "Coletar agora" in home.text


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
        assert "4 registros" in home.text
        assert 'href="/?insurer=demo"' in home.text
        assert "Limpar filtros" not in home.text

        closed = client.get("/?status=REGULARIZADA")
        assert closed.status_code == 200
        assert "1 registro" in closed.text
        assert "Limpar filtros" in closed.text

        everything = client.get("/?status=")
        assert "5 registros" in everything.text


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
        assert "Pendências" in partial.text


def test_coletar_uma_seguradora(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.container.seed_demo()

        response = _post(client, "/collect/demo")
        assert response.status_code == 200
        assert "Coleta concluída: Seguradora Demo." in response.text

        missing = _post(client, "/collect/inexistente")
        assert missing.status_code == 404


def test_pagina_seguradoras_permite_coleta_manual(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        page = client.get("/plugins")
        assert page.status_code == 200
        assert 'action="/plugins/bradesco/collect"' in page.text
        assert 'action="/plugins/demo/collect"' in page.text
        assert "Coletar agora" in page.text
        assert "Disponível" in page.text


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
        assert "Bradesco Seguros: Sucesso" in page.text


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
        assert "Reconectando em segundo plano" in page.text
        assert 'hx-get="/renewal/bradesco/status?mode=plugins"' in page.text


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
        assert "Já existe uma coleta em andamento para demo" in page.text


def test_coleta_de_uma_seguradora_em_andamento_mostra_aviso(settings, monkeypatch) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container

        def raise_busy(slug, **kwargs):
            raise CollectionInProgressError(f"coleta já em andamento: {slug}")

        monkeypatch.setattr(container, "collect", raise_busy)
        response = _post(client, "/collect/demo")

        assert response.status_code == 200
        assert "Já existe uma coleta em andamento para demo" in response.text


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
        assert "Nenhuma seguradora pronta para coletar" in response.text
        assert "Seguradoras" in response.text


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
        assert "1 coleta parcial" in response.text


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
        assert "Coleta parcial: Bradesco Seguros" in response.text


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
        assert "Reconectando" in response.text
        assert 'hx-get="/renewal/bradesco/status"' in response.text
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
        assert "Reconectando" in running.text
        assert 'hx-trigger="every 2s"' in running.text

        monkeypatch.setattr(
            container.renewal,
            "status",
            lambda: RenewalStatus("success", "sessão salva"),
        )
        success = client.get("/renewal/bradesco/status")
        assert success.status_code == 200
        assert "Conexão restabelecida" in success.text
        assert 'hx-post="/collect/bradesco?auto_renew=false"' in success.text
        assert 'hx-trigger="load"' in success.text

        monkeypatch.setattr(
            container.renewal,
            "status",
            lambda: RenewalStatus("error", "tempo esgotado"),
        )
        failed = client.get("/renewal/bradesco/status")
        assert failed.status_code == 200
        assert "Não foi possível restabelecer" in failed.text
        assert "Reconectar manualmente" in failed.text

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
        assert "Coleta concluída: Bradesco Seguros." in response.text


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

        summary = client.get("/").text
        assert "Vencidas e atrasadas" in summary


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
        assert "precisam de ação" in home.text
        assert "Ver em Precisa de ação" in home.text
        assert "status=ACAO" in home.text

        action = client.get("/", params={"status": "ACAO"})
        assert action.status_code == 200
        assert "Ver em Precisa de ação" not in action.text


def test_plugins_mostra_estado_da_coleta_automatica(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/plugins")

        assert response.status_code == 200
        assert "Coleta automática" in response.text
        assert "Desligada" in response.text
        assert "Agenda configurada" in response.text
        assert (
            "Prontas para coleta automática: Allianz Seguros, Bradesco Seguros, Seguradora Demo"
            in response.text
        )
