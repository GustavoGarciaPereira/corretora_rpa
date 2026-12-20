from __future__ import annotations

import threading
from dataclasses import replace

from corretor.application.dto import CollectionJob, CollectionOutcome
from corretor.domain.enums import CollectionJobStatus, RunStatus
from corretor.infrastructure.config import Settings
from corretor.infrastructure.container import Container
from corretor.infrastructure.jobs import CollectionJobRunner


def test_run_daily_job_coleta_marca_vencidas_e_expurga(container, monkeypatch) -> None:
    calls: list = []
    outcome = CollectionOutcome(
        insurer_slug="demo",
        insurer_name="Seguradora Demo",
        status=RunStatus.SUCCESS,
    )
    job = CollectionJob(
        id="job-diario",
        status=CollectionJobStatus.SUCCESS,
        include_discovery=False,
        outcomes=(outcome,),
        finished_at=container.clock.now(),
    )

    def fake_submit_all(**kwargs):
        calls.append(("collect", kwargs))
        return job

    def fake_wait(job_id, timeout=None):
        assert job_id == "job-diario"
        assert timeout is not None
        assert timeout > container.settings.collection_timeout_s
        return job

    monkeypatch.setattr(container.jobs, "submit_all", fake_submit_all)
    monkeypatch.setattr(container.jobs, "wait", fake_wait)
    monkeypatch.setattr(container, "mark_overdue", lambda: calls.append("overdue") or 2)
    monkeypatch.setattr(container, "purge_evidence", lambda: calls.append("purge") or 1)
    monkeypatch.setattr(container, "backup_database", lambda: calls.append("backup"))

    container.run_daily_job()

    assert calls[0] == (
        "collect",
        {"include_discovery": False, "auto_renew": True, "origin": "scheduler"},
    )
    assert calls[1:] == ["overdue", "purge", "backup"]


def test_run_daily_job_nao_trava_com_coleta_lenta(container, monkeypatch) -> None:
    started = threading.Event()
    release = threading.Event()

    class SlowHost:
        def collectable_insurers(self, *, include_discovery: bool = False):
            return [("lenta", "Seguradora Lenta")]

        def collect(self, slug, *, auto_renew=True, wait_for_renewal=True, origin="web"):
            started.set()
            release.wait(timeout=10)
            return CollectionOutcome(slug, slug, RunStatus.SUCCESS)

    monkeypatch.setattr(container, "jobs", CollectionJobRunner(SlowHost(), timeout_s=0.1))
    calls: list[str] = []
    monkeypatch.setattr(container, "mark_overdue", lambda: calls.append("overdue") or 0)
    monkeypatch.setattr(container, "purge_evidence", lambda: calls.append("purge") or 0)

    try:
        container.run_daily_job()
    finally:
        release.set()

    assert started.is_set()
    assert calls == ["overdue", "purge"]


def test_scheduler_status_mostra_execucao_quando_habilitado(settings) -> None:
    enabled_settings = settings.model_copy(update={"enable_scheduler": True})
    instance = Container(enabled_settings)
    try:
        instance.init_db()
        assert instance.scheduler_status()["enabled"] is True
        assert instance.scheduler_status()["running"] is False

        instance.start_scheduler()
        status = instance.scheduler_status()
        assert status["running"] is True
        assert status["next_run_at"] is not None
        assert status["next_run_at_iso"] is not None
    finally:
        instance.shutdown()


def test_auto_collection_avisa_sem_plugin_pronto_no_ambiente_real(settings, monkeypatch) -> None:
    prod_settings: Settings = settings.model_copy(update={"environment": "production"})
    instance = Container(prod_settings)
    try:
        manifests = [
            replace(manifest, status="discovery") for manifest in instance.plugins.manifests()
        ]
        monkeypatch.setattr(instance.plugins, "manifests", lambda: manifests)
        status = instance.auto_collection_status()
        assert status["ready"] == []
        assert "homologação" in status["warning"]
        assert "Seguradora Demo" not in status["discovery"]
    finally:
        instance.shutdown()
