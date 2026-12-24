from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from corretor.application.dto import RunFilters, RunView
from corretor.domain.entities import CollectionRun
from corretor.domain.enums import RunStatus

from .mappers import run_from_model, run_view_from_models
from .models import CollectionRunModel, InsurerModel


def _run_conditions(filters: RunFilters | None) -> list:
    if filters is None:
        return []
    conditions: list = []
    if filters.insurer_slug:
        conditions.append(InsurerModel.slug == filters.insurer_slug)
    if filters.status:
        conditions.append(CollectionRunModel.status == filters.status)
    if filters.started_after is not None:
        conditions.append(CollectionRunModel.started_at >= filters.started_after)
    return conditions


class RunRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def start(self, insurer_id: int, started_at: datetime, origin: str = "") -> CollectionRun:
        model = CollectionRunModel(
            insurer_id=insurer_id,
            status=RunStatus.RUNNING.value,
            started_at=started_at,
            origin=origin,
        )
        self.session.add(model)
        self.session.commit()
        return run_from_model(model)

    def finish(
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
        model = self.session.get(CollectionRunModel, run_id)
        if model is None:
            return
        model.status = status.value
        model.finished_at = finished_at
        model.items_found = items_found
        model.new_count = new_count
        model.resolved_count = resolved_count
        model.error = error
        model.evidence_path = evidence_path
        self.session.commit()

    def fail_running(
        self,
        finished_at: datetime,
        error: str,
        *,
        insurer_id: int | None = None,
    ) -> int:
        """Fecha execuções que ficaram RUNNING após um reinício ou timeout."""
        stmt = select(CollectionRunModel).where(
            CollectionRunModel.status == RunStatus.RUNNING.value
        )
        if insurer_id is not None:
            stmt = stmt.where(CollectionRunModel.insurer_id == insurer_id)
        models = self.session.scalars(stmt).all()
        for model in models:
            model.status = RunStatus.FAILED.value
            model.finished_at = finished_at
            model.error = error
            insurer = self.session.get(InsurerModel, model.insurer_id)
            if insurer is not None:
                insurer.last_run_at = model.started_at
        self.session.commit()
        return len(models)

    def list(
        self,
        limit: int = 20,
        *,
        offset: int = 0,
        filters: RunFilters | None = None,
    ) -> list[RunView]:
        statement = (
            select(CollectionRunModel, InsurerModel)
            .join(InsurerModel, InsurerModel.id == CollectionRunModel.insurer_id)
            .order_by(CollectionRunModel.started_at.desc(), CollectionRunModel.id.desc())
            .offset(max(0, offset))
            .limit(limit)
        )
        conditions = _run_conditions(filters)
        if conditions:
            statement = statement.where(*conditions)
        rows = self.session.execute(statement).all()
        return [run_view_from_models(run, insurer) for run, insurer in rows]

    def count(self, filters: RunFilters | None = None) -> int:
        statement = select(func.count(CollectionRunModel.id)).join(
            InsurerModel, InsurerModel.id == CollectionRunModel.insurer_id
        )
        conditions = _run_conditions(filters)
        if conditions:
            statement = statement.where(*conditions)
        return int(self.session.scalar(statement) or 0)
