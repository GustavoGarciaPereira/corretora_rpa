from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Protocol

from corretor.application.dto import CollectionJob, CollectionOutcome
from corretor.domain.enums import CollectionJobStatus, RunStatus

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 900.0


class CollectionJobHost(Protocol):
    def collectable_insurers(self, *, include_discovery: bool = False) -> list[tuple[str, str]]: ...

    def collect(
        self,
        slug: str,
        *,
        auto_renew: bool = True,
        wait_for_renewal: bool = True,
        origin: str = "web",
    ) -> CollectionOutcome: ...


@dataclass(frozen=True, slots=True)
class _JobRequest:
    job_id: str
    kind: Literal["all", "one"]
    slug: str = ""
    name: str = ""
    include_discovery: bool = True
    auto_renew: bool = True
    origin: str = "web"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _format_seconds(value: float) -> str:
    return f"{value:g}"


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
    """Executa coletas fora do request HTTP, uma por vez, em fila.

    Pedidos concorrentes não são descartados: cada pedido diferente vira um
    job na fila; pedidos idênticos (mesmo escopo/segunda) reaproveitam o job
    ativo. O estado fica em memória; reiniciar o processo web interrompe a fila.
    Cada coleta tem watchdog para não travar o painel nem o job diário.
    """

    MAX_RETAINED_JOBS = 50

    def __init__(self, host: CollectionJobHost, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
        if timeout_s <= 0:
            raise ValueError("timeout_s deve ser positivo")
        self._host = host
        self._timeout_s = float(timeout_s)
        self._lock = threading.Lock()
        self._jobs: dict[str, CollectionJob] = {}
        self._requests: dict[str, _JobRequest] = {}
        self._queue: deque[_JobRequest] = deque()
        self._latest_id: str | None = None
        self._current_id: str | None = None
        self._worker: threading.Thread | None = None
        self._stopping = threading.Event()

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    def _prune(self) -> None:
        if len(self._jobs) <= self.MAX_RETAINED_JOBS:
            return
        for job_id, job in list(self._jobs.items()):
            if len(self._jobs) <= self.MAX_RETAINED_JOBS:
                break
            if job.running or job_id == self._latest_id:
                continue
            self._jobs.pop(job_id, None)
            self._requests.pop(job_id, None)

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
        with self._lock:
            if self._current_id is not None:
                current = self._jobs.get(self._current_id)
                if current is not None and current.running:
                    return current
            if self._latest_id is not None:
                latest = self._jobs.get(self._latest_id)
                if latest is not None and latest.running:
                    return latest
            return None

    def queued_count(self) -> int:
        with self._lock:
            return len(self._queue)

    def _find_active_locked(
        self,
        *,
        kind: Literal["all", "one"],
        slug: str = "",
        include_discovery: bool = True,
    ) -> CollectionJob | None:
        for job_id, request in self._requests.items():
            job = self._jobs.get(job_id)
            if job is None or not job.running:
                continue
            if request.kind != kind:
                continue
            if kind == "one" and request.slug != slug:
                continue
            if kind == "all" and request.include_discovery != include_discovery:
                continue
            return job
        return None

    def _ensure_worker_locked(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(
            target=self._worker_loop,
            name="collection-job-worker",
            daemon=True,
        )
        self._worker.start()

    def _enqueue_locked(self, job: CollectionJob, request: _JobRequest) -> CollectionJob:
        self._jobs[job.id] = job
        self._requests[job.id] = request
        self._latest_id = job.id
        self._queue.append(request)
        self._prune()
        self._ensure_worker_locked()
        return job

    def submit_all(
        self,
        *,
        include_discovery: bool = True,
        auto_renew: bool = True,
        origin: str = "web",
    ) -> CollectionJob:
        with self._lock:
            active = self._find_active_locked(kind="all", include_discovery=include_discovery)
            if active is not None:
                return active
            job = CollectionJob(
                id=uuid.uuid4().hex,
                status=CollectionJobStatus.QUEUED,
                include_discovery=include_discovery,
                created_at=_now(),
            )
            request = _JobRequest(
                job_id=job.id,
                kind="all",
                include_discovery=include_discovery,
                auto_renew=auto_renew,
                origin=origin,
            )
            return self._enqueue_locked(job, request)

    def submit_one(
        self,
        slug: str,
        *,
        name: str = "",
        auto_renew: bool = True,
        origin: str = "web",
    ) -> CollectionJob:
        with self._lock:
            active = self._find_active_locked(kind="one", slug=slug)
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
            request = _JobRequest(
                job_id=job.id,
                kind="one",
                slug=slug,
                name=name or slug,
                auto_renew=auto_renew,
                origin=origin,
            )
            return self._enqueue_locked(job, request)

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
        with self._lock:
            self._drain_queue_locked("atualização interrompida pelo desligamento do painel")

    def _drain_queue_locked(self, error: str) -> None:
        while self._queue:
            request = self._queue.popleft()
            job = self._jobs.get(request.job_id)
            if job is None or job.terminal:
                continue
            self._jobs[request.job_id] = replace(
                job,
                status=CollectionJobStatus.FAILED,
                error=error,
                finished_at=_now(),
            )

    def _worker_loop(self) -> None:
        while True:
            with self._lock:
                if self._stopping.is_set():
                    self._drain_queue_locked("atualização interrompida pelo desligamento do painel")
                    self._worker = None
                    return
                if not self._queue:
                    self._worker = None
                    return
                request = self._queue.popleft()
                self._current_id = request.job_id
            try:
                self._execute(request)
            finally:
                with self._lock:
                    self._current_id = None

    def _execute(self, request: _JobRequest) -> None:
        self._update(
            request.job_id,
            status=CollectionJobStatus.RUNNING,
            started_at=_now(),
        )
        try:
            if request.kind == "all":
                self._run_all(
                    request.job_id,
                    request.include_discovery,
                    request.auto_renew,
                    request.origin,
                )
            else:
                self._run_one(
                    request.job_id,
                    request.slug,
                    request.name,
                    request.auto_renew,
                    request.origin,
                )
        except Exception as exc:  # noqa: BLE001 - o job não pode morrer sem status
            logger.exception("job de coleta %s falhou", request.job_id)
            detail = " ".join(str(exc).split())
            self._finish(
                request.job_id,
                outcomes=[],
                status=CollectionJobStatus.FAILED,
                error=f"falha inesperada: {exc.__class__.__name__}: {detail}",
            )

    def _run_all(self, job_id: str, include_discovery: bool, auto_renew: bool, origin: str) -> None:
        deadline = time.monotonic() + self._timeout_s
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
            remaining = deadline - time.monotonic()
            outcome, kind = self._collect_with_timeout(slug, name, auto_renew, remaining, origin)
            outcomes.append(outcome)
            self._update(
                job_id,
                completed=index + 1,
                outcomes=tuple(outcomes),
            )
            if kind == "timeout":
                self._finish(
                    job_id,
                    outcomes=outcomes,
                    status=_status_for(outcomes),
                    error=f"tempo limite de {_format_seconds(self._timeout_s)}s excedido",
                )
                return
            if kind == "stopped":
                self._finish(
                    job_id,
                    outcomes=outcomes,
                    status=CollectionJobStatus.FAILED,
                    error="atualização interrompida pelo desligamento do painel",
                )
                return
        self._finish(job_id, outcomes=outcomes, status=_status_for(outcomes))

    def _run_one(self, job_id: str, slug: str, name: str, auto_renew: bool, origin: str) -> None:
        insurer_list = self._host.collectable_insurers(include_discovery=True)
        label = next((item[1] for item in insurer_list if item[0] == slug), name or slug)
        self._update(
            job_id,
            completed=0,
            current_slug=slug,
            current_name=label,
        )
        deadline = time.monotonic() + self._timeout_s
        outcome, kind = self._collect_with_timeout(
            slug, label, auto_renew, deadline - time.monotonic(), origin
        )
        if kind == "timeout":
            self._finish(
                job_id,
                outcomes=[outcome],
                status=_status_for([outcome]),
                error=f"tempo limite de {_format_seconds(self._timeout_s)}s excedido",
            )
            return
        if kind == "stopped":
            self._finish(
                job_id,
                outcomes=[outcome],
                status=CollectionJobStatus.FAILED,
                error="atualização interrompida pelo desligamento do painel",
            )
            return
        self._finish(
            job_id,
            outcomes=[outcome],
            status=_status_for([outcome]),
        )

    def _collect_with_timeout(
        self,
        slug: str,
        name: str,
        auto_renew: bool,
        timeout_s: float,
        origin: str = "web",
    ) -> tuple[CollectionOutcome, Literal["ok", "timeout", "stopped"]]:
        if self._stopping.is_set():
            return (
                CollectionOutcome(
                    insurer_slug=slug,
                    insurer_name=name,
                    status=RunStatus.FAILED,
                    error="atualização interrompida pelo desligamento do painel",
                ),
                "stopped",
            )
        if timeout_s <= 0:
            return self._timeout_outcome(slug, name), "timeout"

        outcomes: list[CollectionOutcome] = []
        done = threading.Event()

        def target() -> None:
            outcomes.append(self._collect_safely(slug, name, auto_renew, origin))
            done.set()

        worker = threading.Thread(
            target=target,
            name=f"collection-{slug}",
            daemon=True,
        )
        worker.start()
        deadline = time.monotonic() + timeout_s
        while not done.wait(timeout=min(0.2, max(0.0, deadline - time.monotonic()))):
            if self._stopping.is_set():
                return (
                    CollectionOutcome(
                        insurer_slug=slug,
                        insurer_name=name,
                        status=RunStatus.FAILED,
                        error="atualização interrompida pelo desligamento do painel",
                    ),
                    "stopped",
                )
            if time.monotonic() >= deadline:
                self._abort(slug)
                logger.warning(
                    "coleta de %s excedeu o tempo limite de %ss; job interrompido",
                    slug,
                    _format_seconds(self._timeout_s),
                )
                return self._timeout_outcome(slug, name), "timeout"
        return outcomes[0], "ok"

    def _timeout_outcome(self, slug: str, name: str) -> CollectionOutcome:
        return CollectionOutcome(
            insurer_slug=slug,
            insurer_name=name,
            status=RunStatus.FAILED,
            error=(
                f"tempo limite de {_format_seconds(self._timeout_s)}s excedido ao atualizar {name}"
            ),
        )

    def _abort(self, slug: str) -> None:
        abort = getattr(self._host, "abort_collection", None)
        if not callable(abort):
            return
        try:
            abort(slug)
        except Exception:  # noqa: BLE001 - o timeout não pode falhar por causa do abort
            logger.exception("falha ao abortar coleta de %s", slug)

    def _collect_safely(
        self, slug: str, name: str, auto_renew: bool, origin: str = "web"
    ) -> CollectionOutcome:
        try:
            return self._host.collect(
                slug, auto_renew=auto_renew, wait_for_renewal=True, origin=origin
            )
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


__all__ = ["DEFAULT_TIMEOUT_S", "CollectionJobHost", "CollectionJobRunner"]
