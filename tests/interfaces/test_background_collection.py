from __future__ import annotations

import threading
from dataclasses import replace

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from corretor.application.dto import CollectionOutcome
from corretor.domain.enums import CollectionJobStatus, RunStatus
from corretor.interfaces.web.app import create_app


def _post(client, url, **kwargs):
    if "corretor_csrf" not in client.cookies:
        client.get("/health")
    headers = dict(kwargs.pop("headers", None) or {})
    headers.setdefault("X-CSRF-Token", client.cookies.get("corretor_csrf", ""))
    return client.post(url, headers=headers, **kwargs)


def _async_settings(settings):
    return settings.model_copy(update={"background_collection_enabled": True})


def test_collect_em_background_retorna_status_e_atualiza_painel(settings, monkeypatch) -> None:
    app = create_app(_async_settings(settings))
    started = threading.Event()
    release = threading.Event()

    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()

        def slow_collect(slug, **kwargs):
            started.set()
            release.wait(timeout=5)
            return CollectionOutcome(
                insurer_slug=slug,
                insurer_name="Seguradora Demo",
                status=RunStatus.SUCCESS,
                items_found=1,
            )

        monkeypatch.setattr(container, "collect", slow_collect)

        response = _post(client, "/collect")
        assert response.status_code == 200
        initial_soup = BeautifulSoup(response.text, "html.parser")
        initial_status = initial_soup.select_one("#collection-status")
        assert initial_status is not None
        assert initial_status["data-status"] in {"QUEUED", "RUNNING"}

        job = container.jobs.latest()
        assert job is not None
        assert job.running is True
        assert started.wait(timeout=5)

        health = client.get("/health").json()
        assert health["collection"]["running"] is True
        assert health["collection"]["job"]["id"] == job.id
        assert health["collection"]["job"]["status"] in {"QUEUED", "RUNNING"}

        release.set()
        finished = container.jobs.wait(job.id, timeout=5)
        assert finished is not None
        assert finished.status is CollectionJobStatus.SUCCESS

        status = client.get(f"/collection/status/{job.id}")
        assert status.status_code == 200
        assert status.headers["HX-Trigger"] == "collection-finished"
        status_soup = BeautifulSoup(status.text, "html.parser")
        status_box = status_soup.select_one("#collection-status")
        assert status_box is not None
        assert status_box["data-status"] == "SUCCESS"
        assert (
            status_soup.select_one("[data-outcome-insurer='demo'][data-outcome-status='SUCCESS']")
            is not None
        )

        partial = client.get("/dashboard")
        assert partial.status_code == 200
        partial_soup = BeautifulSoup(partial.text, "html.parser")
        assert partial_soup.select_one("#collection-status[data-status='RUNNING']") is None
        assert partial_soup.select_one("[data-testid='pendencies-panel']") is not None

        home = client.get("/")
        assert home.status_code == 200
        home_soup = BeautifulSoup(home.text, "html.parser")
        assert home_soup.select_one("#dashboard-content") is not None


def test_collect_one_em_background(settings, monkeypatch) -> None:
    app = create_app(_async_settings(settings))
    with TestClient(app) as client:
        container = app.state.container
        container.seed_demo()

        calls = {}

        def fake_collect(slug, **kwargs):
            calls.update(kwargs)
            return CollectionOutcome(
                insurer_slug=slug,
                insurer_name="Seguradora Demo",
                status=RunStatus.SUCCESS,
                items_found=1,
            )

        monkeypatch.setattr(container, "collect", fake_collect)

        response = _post(client, "/collect/demo?auto_renew=false")
        assert response.status_code == 200
        response_soup = BeautifulSoup(response.text, "html.parser")
        status_box = response_soup.select_one("#collection-status")
        assert status_box is not None
        assert status_box["data-status"] in {"QUEUED", "RUNNING", "SUCCESS"}

        job = container.jobs.latest()
        assert job is not None
        finished = container.jobs.wait(job.id, timeout=5)
        assert finished is not None
        assert finished.status is CollectionJobStatus.SUCCESS
        assert [outcome.insurer_slug for outcome in finished.outcomes] == ["demo"]
        assert calls == {"auto_renew": False, "wait_for_renewal": True, "origin": "web"}


def test_status_de_job_inexistente_retorna_404(settings) -> None:
    app = create_app(_async_settings(settings))
    with TestClient(app) as client:
        response = client.get("/collection/status/inexistente")
        assert response.status_code == 404


def test_polling_de_job_perdido_encerra_sem_loop(settings) -> None:
    app = create_app(_async_settings(settings))
    with TestClient(app) as client:
        response = client.get(
            "/collection/status/inexistente",
            headers={"HX-Request": "true"},
        )
        assert response.status_code == 200
        missing_soup = BeautifulSoup(response.text, "html.parser")
        missing = missing_soup.select_one("#collection-status")
        assert missing is not None
        assert missing["data-status"] == "missing"
        assert "hx-get" not in response.text
        assert "hx-trigger" not in response.text


def test_coleta_de_plugin_em_background(settings, monkeypatch) -> None:
    app = create_app(_async_settings(settings))
    with TestClient(app) as client:
        container = app.state.container
        calls = {}

        def fake_collect(slug, **kwargs):
            calls.update(kwargs)
            return CollectionOutcome(
                insurer_slug=slug,
                insurer_name="Seguradora Demo",
                status=RunStatus.SUCCESS,
                items_found=1,
            )

        monkeypatch.setattr(container, "collect", fake_collect)

        response = _post(client, "/plugins/demo/collect", follow_redirects=False)
        assert response.status_code == 303
        location = response.headers["location"]
        assert location.startswith("/plugins?job_id=")

        job = container.jobs.latest()
        assert job is not None
        finished = container.jobs.wait(job.id, timeout=5)
        assert finished is not None
        assert finished.status is CollectionJobStatus.SUCCESS
        assert calls == {"auto_renew": True, "wait_for_renewal": True, "origin": "web"}

        page = client.get(location)
        assert page.status_code == 200
        page_soup = BeautifulSoup(page.text, "html.parser")
        page_status = page_soup.select_one("#collection-status")
        assert page_status is not None
        assert page_status["data-status"] == "SUCCESS"
        assert (
            page_soup.select_one("[data-outcome-insurer='demo'][data-outcome-status='SUCCESS']")
            is not None
        )

        status = client.get(f"/collection/status/{job.id}?mode=plugins")
        assert status.status_code == 200
        assert status.headers["HX-Refresh"] == "true"


def test_collectable_insurers_inclui_discovery_apenas_no_manual(container, monkeypatch) -> None:
    with container.session() as store:
        store.create_insurer("demo", "Seguradora Demo", "demo")
        store.create_insurer("bradesco", "Bradesco Seguros", "bradesco")
    manifests = [
        replace(manifest, status="discovery") if manifest.slug == "bradesco" else manifest
        for manifest in container.plugins.manifests()
    ]
    monkeypatch.setattr(container.plugins, "manifests", lambda: manifests)

    automatic = [slug for slug, _ in container.collectable_insurers()]
    manual = {slug for slug, _ in container.collectable_insurers(include_discovery=True)}

    assert automatic == ["demo"]
    assert manual == {"demo", "bradesco"}
