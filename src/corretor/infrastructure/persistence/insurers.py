from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from corretor.application.dto import InsurerHealth
from corretor.domain.entities import Insurer
from corretor.domain.enums import RunStatus

from .mappers import insurer_from_model
from .models import CollectionRunModel, InsurerModel


class InsurerRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_slug(self, slug: str) -> Insurer | None:
        model = self.session.scalar(select(InsurerModel).where(InsurerModel.slug == slug))
        return insurer_from_model(model) if model else None

    def list_all(self) -> list[Insurer]:
        models = self.session.scalars(select(InsurerModel).order_by(InsurerModel.name)).all()
        return [insurer_from_model(model) for model in models]

    def list_active(self) -> list[Insurer]:
        models = self.session.scalars(
            select(InsurerModel).where(InsurerModel.active.is_(True)).order_by(InsurerModel.name)
        ).all()
        return [insurer_from_model(model) for model in models]

    def create(self, slug: str, name: str, adapter: str, active: bool = True) -> Insurer:
        existing = self.session.scalar(select(InsurerModel).where(InsurerModel.slug == slug))
        if existing is not None:
            return insurer_from_model(existing)
        model = InsurerModel(slug=slug, name=name, adapter=adapter, active=active)
        self.session.add(model)
        self.session.commit()
        return insurer_from_model(model)

    def set_run_times(
        self, insurer_id: int, last_run_at: datetime, last_success_at: datetime | None
    ) -> None:
        model = self.session.get(InsurerModel, insurer_id)
        if model is None:
            return
        model.last_run_at = last_run_at
        if last_success_at is not None:
            model.last_success_at = last_success_at
        self.session.commit()

    def list_health(self, stale_before: datetime) -> list[InsurerHealth]:
        insurers = self.session.scalars(select(InsurerModel).order_by(InsurerModel.name)).all()
        latest_by_insurer: dict[int, CollectionRunModel] = {}
        insurer_ids = [insurer.id for insurer in insurers]
        if insurer_ids:
            ranked = (
                select(
                    CollectionRunModel.id.label("run_id"),
                    func.row_number()
                    .over(
                        partition_by=CollectionRunModel.insurer_id,
                        order_by=(
                            CollectionRunModel.started_at.desc(),
                            CollectionRunModel.id.desc(),
                        ),
                    )
                    .label("position"),
                )
                .where(CollectionRunModel.insurer_id.in_(insurer_ids))
                .subquery()
            )
            latest_runs = self.session.scalars(
                select(CollectionRunModel)
                .join(ranked, CollectionRunModel.id == ranked.c.run_id)
                .where(ranked.c.position == 1)
            ).all()
            latest_by_insurer = {run.insurer_id: run for run in latest_runs}
        result: list[InsurerHealth] = []
        for insurer in insurers:
            last_run = latest_by_insurer.get(insurer.id)
            is_stale = insurer.last_success_at is None or insurer.last_success_at < stale_before
            result.append(
                InsurerHealth(
                    slug=insurer.slug,
                    name=insurer.name,
                    active=insurer.active,
                    last_run_at=insurer.last_run_at,
                    last_success_at=insurer.last_success_at,
                    is_stale=is_stale,
                    last_status=RunStatus(last_run.status) if last_run else None,
                    last_error=last_run.error if last_run else "",
                )
            )
        return result
