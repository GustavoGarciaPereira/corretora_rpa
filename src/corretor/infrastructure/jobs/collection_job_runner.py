from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Protocol

from corretor.application.dto import CollectionJob, CollectionOutcome
from corretor.domain.enums import CollectionJobStatus, RunStatus

logger = logging.getLogger(__name__)


class CollectionJobHost(Protocol):
    def collectable_insurers(self, *, include_discovery: bool = False) -> list[tuple[str, str]]: ...

    def collect(
        self,
        slug: str,
        *,
        auto_renew: bool = True,
        wait_for_renewal: bool = True,
    ) -> CollectionOutcome: ...


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _status_for(outcomes: list[CollectionOutcome]) -> CollectionJobStatus:
    if not outcomes:
        return CollectionJobStatus.FAILED
    statuses = [outcome.status for outcome in outcomes]
    if all(status is RunStatus.SUCCESS for status in statuses):
        return CollectionJobStatus.SUCCESS
    if any(status is RunStatus.PARTIAL for status in statuses):
        return CollectionJobStatus.PARTIAL
    if any(status is RunStatus.SUCCESS for status in statuses):
        return CollectionJobStatus.PARTIAL
    if any(status is RunStatus.NEEDS_ATTENTION for status in statuses):
        return CollectionJobStatus.NEEDS_ATTENTION
    return CollectionJobStatus.FAILED


class CollectionJobRunner:
    """Executa coletas fora do request HTTP, uma por vez.

    O estado fica em memória; reiniciar o processo web interrompe o job. Essa é
    uma solução de transição: a Fase 4 move o coletor para um worker separado.
    """

    MAX_RETAINED_JOBS = 50

    def __init__(self, host: CollectionJobHost) -> None:
        self._host = host
        self._lock = threading.Lock()
        self._jobs: dict[str, CollectionJob] = {}
        self._latest_id: str | None = None
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()

    def _prune(self) -> None:
        if len(self._jobs) <= self.MAX_RETAINED_JOBS:
            return
        for job_id, job in list(self._jobs.items()):
            if len(self._jobs) <= self.MAX_RETAINED_JOBS:
                break
            if job.running or job_id == self._latest_id:
                continue
            self._jobs.pop(job_id, None)

    def _store(self, job: CollectionJob) -> CollectionJob:
        with self._lock:
            self._jobs[job.id] = job
            self._latest_id = job.id
            self._prune()
        return job

    def _update(self, job_id: str, **changes: object) -> CollectionJob | None:
        with self._lock:
            current = self._jobs.get(job_id)
            if current is None:
                return None
            updated = replace(current, **changes)
            self._jobs[job_id] = updated
            return updated

    def get(self, job_id: str) -> CollectionJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def latest(self) -> CollectionJob | None:
        with self._lock:
            if self._latest_id is None:
                return None
            return self._jobs.get(self._latest_id)

    def running(self) -> CollectionJob | None:
        job = self.latest()
        if job is not None and job.running:
            return job
        return None

    def _start(self, target, *args) -> None:
        self._thread = threading.Thread(
            target=target,
            args=args,
            name=f"collection-job-{uuid.uuid4().hex[:8]}",
            daemon=True,
        )
        self._thread.start()

    def submit_all(
        self,
        *,
        include_discovery: bool = True,
        auto_renew: bool = True,
    ) -> CollectionJob:
        active = self.running()
        if active is not None:
            return active
        job = CollectionJob(
            id=uuid.uuid4().hex,
            status=CollectionJobStatus.QUEUED,
            include_discovery=include_discovery,
            created_at=_now(),
        )
        self._store(job)
        self._start(self._run_all, job.id, include_discovery, auto_renew)
        return job

    def submit_one(
        self,
        slug: str,
        *,
        name: str = "",
        auto_renew: bool = True,
    ) -> CollectionJob:
        active = self.running()
        if active is not None:
            return active
        job = CollectionJob(
            id=uuid.uuid4().hex,
            status=CollectionJobStatus.QUEUED,
            include_discovery=True,
            total=1,
            current_slug=slug,
            current_name=name or slug,
            created_at=_now(),
        )
        self._store(job)
        self._start(self._run_one, job.id, slug, auto_renew)
        return job

    def wait(self, job_id: str, timeout: float = 30.0) -> CollectionJob | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.get(job_id)
            if job is None or job.terminal:
                return job
            time.sleep(0.01)
        return self.get(job_id)

    def shutdown(self) -> None:
        self._stopping.set()

    def _run_all(self, job_id: str, include_discovery: bool, auto_renew: bool) -> None:
        self._update(
            job_id,
            status=CollectionJobStatus.RUNNING,
            started_at=_now(),
        )
        try:
            insurers = self._host.collectable_insurers(include_discovery=include_discovery)
            self._update(job_id, total=len(insurers))
            if not insurers:
                self._finish(
                    job_id,
                    outcomes=[],
                    status=CollectionJobStatus.FAILED,
                    error="nenhuma seguradora disponível para atualização",
                )
                return
            outcomes: list[CollectionOutcome] = []
            for index, (slug, name) in enumerate(insurers):
                if self._stopping.is_set():
                    self._finish(
                        job_id,
                        outcomes=outcomes,
                        status=CollectionJobStatus.FAILED,
                        error="atualização interrompida pelo desligamento do painel",
                    )
                    return
                self._update(
                    job_id,
                    completed=index,
                    current_slug=slug,
                    current_name=name,
                )
                outcome = self._collect_safely(slug, name, auto_renew)
                outcomes.append(outcome)
                self._update(
                    job_id,
                    completed=index + 1,
                    outcomes=tuple(outcomes),
                )
            self._finish(job_id, outcomes=outcomes, status=_status_for(outcomes))
        except Exception as exc:  # noqa: BLE001 - o job não pode morrer sem status
            logger.exception("job de coleta %s falhou", job_id)
            detail = " ".join(str(exc).split())
            self._finish(
                job_id,
                outcomes=[],
                status=CollectionJobStatus.FAILED,
                error=f"falha inesperada: {exc.__class__.__name__}: {detail}",
            )

    def _run_one(self, job_id: str, slug: str, auto_renew: bool) -> None:
        self._update(
            job_id,
            status=CollectionJobStatus.RUNNING,
            started_at=_now(),
            completed=0,
        )
        try:
            name = self._host.collectable_insurers(include_discovery=True)
            label = next((item[1] for item in name if item[0] == slug), slug)
            outcome = self._collect_safely(slug, label, auto_renew)
            self._finish(
                job_id,
                outcomes=[outcome],
                status=_status_for([outcome]),
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("job de coleta %s falhou", job_id)
            detail = " ".join(str(exc).split())
            self._finish(
                job_id,
                outcomes=[],
                status=CollectionJobStatus.FAILED,
                error=f"falha inesperada: {exc.__class__.__name__}: {detail}",
            )

    def _collect_safely(self, slug: str, name: str, auto_renew: bool) -> CollectionOutcome:
        try:
            return self._host.collect(slug, auto_renew=auto_renew, wait_for_renewal=True)
        except Exception as exc:  # noqa: BLE001 - registra a falha e segue
            logger.exception("falha ao coletar %s em background", slug)
            detail = " ".join(str(exc).split())
            return CollectionOutcome(
                insurer_slug=slug,
                insurer_name=name,
                status=RunStatus.FAILED,
                error=f"{exc.__class__.__name__}: {detail}",
            )

    def _finish(
        self,
        job_id: str,
        *,
        outcomes: list[CollectionOutcome],
        status: CollectionJobStatus,
        error: str = "",
    ) -> None:
        self._update(
            job_id,
            status=status,
            outcomes=tuple(outcomes),
            completed=len(outcomes) if outcomes else 0,
            current_slug="",
            current_name="",
            finished_at=_now(),
            error=error,
        )


__all__ = ["CollectionJobHost", "CollectionJobRunner"]
