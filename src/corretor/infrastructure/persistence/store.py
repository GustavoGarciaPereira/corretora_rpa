from __future__ import annotations

from datetime import date, datetime

from sqlalchemy.orm import Session

from corretor.application.dto import (
    InsurerHealth,
    PendencyDetail,
    PendencyFilters,
    PendencyUpdate,
    PendencyView,
    RunFilters,
    RunView,
    Summary,
)
from corretor.application.ports import ApplyStats, DiffResult, Snapshot
from corretor.domain.entities import CollectionRun, Insurer
from corretor.domain.enums import RunStatus, WorkflowStatus

from .insurers import InsurerRepository
from .pendencies import PendencyRepository
from .runs import RunRepository


class SqlAlchemyStore:
    """Fachada do port ``Store`` sobre os repositórios de cada agregado."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self._insurers = InsurerRepository(session)
        self._pendencies = PendencyRepository(session)
        self._runs = RunRepository(session)

    def get_insurer_by_slug(self, slug: str) -> Insurer | None:
        return self._insurers.get_by_slug(slug)

    def list_insurers(self) -> list[Insurer]:
        return self._insurers.list_all()

    def list_producers(self) -> list[str]:
        return self._pendencies.list_producers()

    def list_active_insurers(self) -> list[Insurer]:
        return self._insurers.list_active()

    def create_insurer(self, slug: str, name: str, adapter: str, active: bool = True) -> Insurer:
        return self._insurers.create(slug, name, adapter, active=active)

    def start_run(self, insurer_id: int, started_at: datetime, origin: str = "") -> CollectionRun:
        return self._runs.start(insurer_id, started_at, origin)

    def finish_run(
        self,
        run_id: int,
        status: RunStatus,
        finished_at: datetime,
        items_found: int,
        new_count: int,
        resolved_count: int,
        error: str,
        evidence_path: str,
    ) -> None:
        self._runs.finish(
            run_id,
            status,
            finished_at,
            items_found,
            new_count,
            resolved_count,
            error,
            evidence_path,
        )

    def set_insurer_run_times(
        self, insurer_id: int, last_run_at: datetime, last_success_at: datetime | None
    ) -> None:
        self._insurers.set_run_times(insurer_id, last_run_at, last_success_at)

    def fail_running_runs(
        self,
        finished_at: datetime,
        error: str,
        *,
        insurer_id: int | None = None,
    ) -> int:
        return self._runs.fail_running(finished_at, error, insurer_id=insurer_id)

    def load_snapshot(self, insurer_id: int) -> Snapshot:
        return self._pendencies.load_snapshot(insurer_id)

    def apply_diff(
        self,
        insurer_id: int,
        diff: DiffResult,
        collected_at: datetime,
        origin: str = "",
    ) -> ApplyStats:
        return self._pendencies.apply_diff(insurer_id, diff, collected_at, origin=origin)

    def list_pendencies(self, filters: PendencyFilters, today: date) -> list[PendencyView]:
        return self._pendencies.list_pendencies(filters, today)

    def count_by_status(self, filters: PendencyFilters, status: WorkflowStatus) -> int:
        return self._pendencies.count_by_status(filters, status)

    def summary(
        self,
        today: date,
        filters: PendencyFilters | None = None,
    ) -> Summary:
        return self._pendencies.summary(today, filters)

    def get_pendency_detail(self, pendency_id: int, today: date) -> PendencyDetail | None:
        return self._pendencies.get_pendency_detail(pendency_id, today)

    def update_pendency(
        self,
        pendency_id: int,
        update: PendencyUpdate,
        note: str,
        now: datetime,
        today: date,
        actor: str = "",
    ) -> PendencyDetail | None:
        return self._pendencies.update_pendency(pendency_id, update, note, now, today, actor=actor)

    def update_status(
        self,
        pendency_id: int,
        status: WorkflowStatus,
        now: datetime,
        today: date,
        note: str = "",
        actor: str = "",
    ) -> PendencyView | None:
        return self._pendencies.update_status(
            pendency_id, status, now, today, note=note, actor=actor
        )

    def mark_overdue(self, today: date, now: datetime, actor: str = "sistema") -> int:
        return self._pendencies.mark_overdue(today, now, actor=actor)

    def purge_expired(
        self,
        data_cutoff: datetime,
        closed_cutoff: datetime,
    ) -> dict[str, int]:
        return self._pendencies.purge_expired(data_cutoff, closed_cutoff)

    def list_runs(
        self,
        limit: int = 20,
        *,
        offset: int = 0,
        filters: RunFilters | None = None,
    ) -> list[RunView]:
        return self._runs.list(limit, offset=offset, filters=filters)

    def count_runs(self, filters: RunFilters | None = None) -> int:
        return self._runs.count(filters)

    def list_insurer_health(self, stale_before: datetime) -> list[InsurerHealth]:
        return self._insurers.list_health(stale_before)
