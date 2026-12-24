from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta

from sqlalchemy import delete, false, func, or_, select
from sqlalchemy.orm import Session

from corretor.application.dto import (
    ACTION_FILTER,
    OPEN_FILTER,
    OVERDUE_FILTER,
    SEM_PRODUTOR,
    PendencyDetail,
    PendencyFilters,
    PendencyUpdate,
    PendencyView,
    Summary,
)
from corretor.application.logic import (
    StatusTransition,
    diff_field,
    discarded_reappearance_transition,
    initial_detection_transition,
    overdue_transition,
    regularization_transition,
    reopening_transition,
    status_change_transition,
    treatment_event_note,
)
from corretor.application.ports import ApplyStats, DiffResult, ExistingInstallment, Snapshot
from corretor.domain.entities import FieldChange, installment_key
from corretor.domain.enums import CLOSED_STATUSES, OPEN_STATUSES, PendencyKind, WorkflowStatus

from .mappers import (
    event_from_model,
    installment_from_model,
    pendency_from_model,
    pendency_view_from_models,
    policy_from_model,
    serialize_changes,
)
from .models import (
    CollectionRunModel,
    InstallmentModel,
    InsurerModel,
    PendencyEventModel,
    PendencyModel,
    PolicyModel,
)

OPEN_VALUES = tuple(status.value for status in OPEN_STATUSES)


def _scope_conditions(filters: PendencyFilters) -> list:
    """Filtros de escopo do painel; o status fica só na tabela."""
    conditions: list = []
    if filters.insurer_slug:
        conditions.append(InsurerModel.slug == filters.insurer_slug)
    if filters.kind:
        try:
            kind = PendencyKind(filters.kind)
        except ValueError:
            conditions.append(false())
        else:
            conditions.append(PolicyModel.kind == kind.value)
    if filters.producer:
        if filters.producer == SEM_PRODUTOR:
            conditions.append(func.trim(PolicyModel.producer) == "")
        else:
            conditions.append(func.trim(PolicyModel.producer) == filters.producer)
    if filters.q:
        escaped = filters.q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        term = f"%{escaped}%"
        conditions.append(
            or_(
                PolicyModel.insured_name.ilike(term, escape="\\"),
                PolicyModel.policy_number.ilike(term, escape="\\"),
                InsurerModel.name.ilike(term, escape="\\"),
            )
        )
    return conditions


class PendencyRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list_producers(self) -> list[str]:
        values = self.session.scalars(select(PolicyModel.producer).distinct()).all()
        return sorted({(value or "").strip() for value in values}, key=str.casefold)

    def load_snapshot(self, insurer_id: int) -> Snapshot:
        policies = self.session.scalars(
            select(PolicyModel).where(PolicyModel.insurer_id == insurer_id)
        ).all()
        policy_map = {
            (PendencyKind(model.kind), model.policy_number): policy_from_model(model)
            for model in policies
        }

        rows = self.session.execute(
            select(PolicyModel, InstallmentModel, PendencyModel)
            .join(InstallmentModel, InstallmentModel.policy_id == PolicyModel.id)
            .join(PendencyModel, PendencyModel.installment_id == InstallmentModel.id)
            .where(PolicyModel.insurer_id == insurer_id)
        ).all()

        items: dict[tuple[PendencyKind, str, int, date], ExistingInstallment] = {}
        for policy_model, installment_model, pendency_model in rows:
            policy = policy_from_model(policy_model)
            installment = installment_from_model(installment_model)
            key = installment_key(
                PendencyKind(policy_model.kind),
                policy.policy_number,
                installment.number,
                installment.due_date,
            )
            items[key] = ExistingInstallment(
                kind=PendencyKind(policy_model.kind),
                policy_number=policy.policy_number,
                installment=installment,
                pendency=pendency_from_model(pendency_model),
            )
        return Snapshot(policies=policy_map, items=items)

    def apply_diff(
        self,
        insurer_id: int,
        diff: DiffResult,
        collected_at: datetime,
        origin: str = "",
    ) -> ApplyStats:
        actor = f"coleta:{origin}" if origin else "coleta"
        reopened_keys = {
            installment_key(item.kind, item.policy_number, item.installment_number, item.due_date)
            for item in diff.reopened
        }
        discarded_keys = {
            installment_key(item.kind, item.policy_number, item.installment_number, item.due_date)
            for item in diff.discarded_reappeared
        }

        try:
            policies = {
                (PendencyKind(model.kind), model.policy_number): model
                for model in self.session.scalars(
                    select(PolicyModel).where(PolicyModel.insurer_id == insurer_id)
                )
            }
            existing_rows = self.session.execute(
                select(InstallmentModel, PendencyModel, PolicyModel)
                .join(PolicyModel, PolicyModel.id == InstallmentModel.policy_id)
                .outerjoin(PendencyModel, PendencyModel.installment_id == InstallmentModel.id)
                .where(PolicyModel.insurer_id == insurer_id)
            ).all()
            installments_by_key: dict[tuple[PendencyKind, str, int, date], InstallmentModel] = {}
            pendencies_by_key: dict[tuple[PendencyKind, str, int, date], PendencyModel] = {}
            installments_by_id: dict[int, InstallmentModel] = {}
            pendencies_by_id: dict[int, PendencyModel] = {}
            for installment_model, pendency_model, policy_model in existing_rows:
                key = (
                    PendencyKind(policy_model.kind),
                    policy_model.policy_number,
                    installment_model.number,
                    installment_model.due_date,
                )
                installments_by_key[key] = installment_model
                if installment_model.id is not None:
                    installments_by_id[installment_model.id] = installment_model
                if pendency_model is not None:
                    pendencies_by_key[key] = pendency_model
                    if pendency_model.id is not None:
                        pendencies_by_id[pendency_model.id] = pendency_model

            for item in diff.incoming:
                policy_key = (item.kind, item.policy_number)
                policy_model = policies.get(policy_key)
                if policy_model is None:
                    policy_model = PolicyModel(
                        insurer_id=insurer_id,
                        kind=item.kind.value,
                        policy_number=item.policy_number,
                        insured_name=item.insured_name,
                        branch=item.branch,
                        producer=item.producer,
                    )
                    self.session.add(policy_model)
                    policies[policy_key] = policy_model
                else:
                    policy_model.kind = item.kind.value
                    policy_model.insured_name = item.insured_name
                    policy_model.branch = item.branch
                    policy_model.producer = item.producer

                key = (
                    item.kind,
                    item.policy_number,
                    item.installment_number,
                    item.due_date,
                )
                installment_model = installments_by_key.get(key)
                if installment_model is None:
                    installment_model = InstallmentModel(
                        policy=policy_model,
                        number=item.installment_number,
                        due_date=item.due_date,
                        amount_cents=item.amount_cents,
                        first_seen_at=collected_at,
                        last_seen_at=collected_at,
                        is_active=True,
                    )
                    self.session.add(installment_model)
                    installments_by_key[key] = installment_model

                installment_model.amount_cents = item.amount_cents
                installment_model.boleto_url = item.boleto_url
                installment_model.boleto_code = item.boleto_code
                installment_model.external_id = item.external_id
                installment_model.alerts = item.alerts
                installment_model.payment_method = item.payment_method
                installment_model.adjusted_vigency = item.adjusted_vigency
                installment_model.insurer_status = item.insurer_status
                installment_model.is_active = True
                installment_model.last_seen_at = collected_at

                pendency_model = pendencies_by_key.get(key)
                if pendency_model is None:
                    transition = initial_detection_transition()
                    pendency_model = PendencyModel(
                        installment=installment_model,
                        workflow_status=transition.to_status.value,
                        deadline=item.deadline,
                        assigned_to=item.producer,
                        created_at=collected_at,
                        updated_at=collected_at,
                    )
                    self.session.add(pendency_model)
                    pendencies_by_key[key] = pendency_model
                    self._add_event(
                        pendency_model,
                        transition.from_status,
                        transition.to_status,
                        transition.note,
                        collected_at,
                        actor=actor,
                        changes=transition.changes,
                    )
                else:
                    current = WorkflowStatus(pendency_model.workflow_status)
                    if key in reopened_keys:
                        transition = reopening_transition(current)
                        if transition is not None:
                            if pendency_model.deadline is None:
                                pendency_model.deadline = item.deadline
                            self._apply_transition(pendency_model, transition, collected_at, actor)
                    elif key in discarded_keys:
                        transition = discarded_reappearance_transition(current)
                        if transition is not None:
                            self._apply_transition(pendency_model, transition, collected_at, actor)
                    else:
                        if pendency_model.deadline is None:
                            pendency_model.deadline = item.deadline
                        if not pendency_model.assigned_to and item.producer:
                            pendency_model.assigned_to = item.producer

            for existing in diff.missing:
                if existing.installment.id is None or existing.pendency.id is None:
                    continue
                installment_model = installments_by_id.get(existing.installment.id)
                if installment_model is None:
                    continue
                installment_model.is_active = False
                pendency_model = pendencies_by_id.get(existing.pendency.id)
                if pendency_model is None:
                    continue
                transition = regularization_transition(
                    WorkflowStatus(pendency_model.workflow_status), collected_at
                )
                if transition is not None:
                    self._apply_transition(pendency_model, transition, collected_at, actor)

            self.session.commit()
        except Exception:
            self.session.rollback()
            raise

        return ApplyStats(
            new_count=len(diff.new),
            resolved_count=diff.resolved_count,
        )

    def _apply_transition(
        self,
        pendency: PendencyModel,
        transition: StatusTransition,
        occurred_at: datetime,
        actor: str,
    ) -> None:
        if transition.changes_status:
            pendency.workflow_status = transition.to_status.value
            pendency.updated_at = occurred_at
        self._add_event(
            pendency,
            transition.from_status,
            transition.to_status,
            transition.note,
            occurred_at,
            actor=actor,
            changes=transition.changes,
        )

    def _add_event(
        self,
        pendency: PendencyModel,
        from_status: WorkflowStatus | None,
        to_status: WorkflowStatus,
        note: str,
        created_at: datetime,
        *,
        actor: str = "",
        changes: Sequence[FieldChange] = (),
    ) -> None:
        self.session.add(
            PendencyEventModel(
                pendency=pendency,
                from_status=from_status.value if from_status else None,
                to_status=to_status.value,
                note=note,
                actor=actor,
                changes=serialize_changes(changes),
                created_at=created_at,
            )
        )

    def list_pendencies(self, filters: PendencyFilters, today: date) -> list[PendencyView]:
        stmt = (
            select(PendencyModel, InstallmentModel, PolicyModel, InsurerModel)
            .join(InstallmentModel, InstallmentModel.id == PendencyModel.installment_id)
            .join(PolicyModel, PolicyModel.id == InstallmentModel.policy_id)
            .join(InsurerModel, InsurerModel.id == PolicyModel.insurer_id)
        )

        conditions = _scope_conditions(filters)
        if conditions:
            stmt = stmt.where(*conditions)

        if filters.status == OPEN_FILTER:
            stmt = stmt.where(PendencyModel.workflow_status.in_(OPEN_VALUES))
        elif filters.status == OVERDUE_FILTER:
            stmt = stmt.where(
                PendencyModel.workflow_status.in_((*OPEN_VALUES, WorkflowStatus.VENCIDA.value)),
                InstallmentModel.due_date < today,
            )
        elif filters.status == ACTION_FILTER:
            stmt = stmt.where(
                PendencyModel.workflow_status.in_((*OPEN_VALUES, WorkflowStatus.VENCIDA.value))
            )
        elif filters.status:
            try:
                status = WorkflowStatus(filters.status)
            except ValueError:
                return []
            stmt = stmt.where(PendencyModel.workflow_status == status.value)

        stmt = stmt.order_by(InstallmentModel.due_date.asc(), PolicyModel.insured_name.asc())

        rows = self.session.execute(stmt).all()
        return [
            pendency_view_from_models(pendency, installment, policy, insurer, today)
            for pendency, installment, policy, insurer in rows
        ]

    def count_by_status(self, filters: PendencyFilters, status: WorkflowStatus) -> int:
        """Conta pendências em um status dentro do escopo (sem filtro de status)."""
        stmt = (
            select(func.count(PendencyModel.id))
            .join(InstallmentModel, InstallmentModel.id == PendencyModel.installment_id)
            .join(PolicyModel, PolicyModel.id == InstallmentModel.policy_id)
            .join(InsurerModel, InsurerModel.id == PolicyModel.insurer_id)
            .where(PendencyModel.workflow_status == status.value)
        )
        conditions = _scope_conditions(filters)
        if conditions:
            stmt = stmt.where(*conditions)
        return int(self.session.scalar(stmt) or 0)

    def summary(
        self,
        today: date,
        filters: PendencyFilters | None = None,
    ) -> Summary:
        filters = filters or PendencyFilters()
        base = (
            select(func.count(PendencyModel.id))
            .join(InstallmentModel, InstallmentModel.id == PendencyModel.installment_id)
            .join(PolicyModel, PolicyModel.id == InstallmentModel.policy_id)
            .join(InsurerModel, InsurerModel.id == PolicyModel.insurer_id)
        )
        conditions = _scope_conditions(filters)
        if conditions:
            base = base.where(*conditions)

        total_open = (
            self.session.scalar(base.where(PendencyModel.workflow_status.in_(OPEN_VALUES))) or 0
        )
        due_soon = (
            self.session.scalar(
                base.where(
                    PendencyModel.workflow_status.in_(OPEN_VALUES),
                    InstallmentModel.due_date >= today,
                    InstallmentModel.due_date <= today + timedelta(days=7),
                )
            )
            or 0
        )
        overdue = (
            self.session.scalar(
                base.where(
                    PendencyModel.workflow_status.in_((*OPEN_VALUES, WorkflowStatus.VENCIDA.value)),
                    InstallmentModel.due_date < today,
                )
            )
            or 0
        )
        insurer_stmt = select(func.count(InsurerModel.id)).where(InsurerModel.active.is_(True))
        if filters.insurer_slug:
            insurer_stmt = insurer_stmt.where(InsurerModel.slug == filters.insurer_slug)
        total_insurers = self.session.scalar(insurer_stmt) or 0
        return Summary(
            total_open=int(total_open),
            due_soon=int(due_soon),
            overdue=int(overdue),
            total_insurers=int(total_insurers),
        )

    def _view_by_id(self, pendency_id: int):
        return self.session.execute(
            select(PendencyModel, InstallmentModel, PolicyModel, InsurerModel)
            .join(InstallmentModel, InstallmentModel.id == PendencyModel.installment_id)
            .join(PolicyModel, PolicyModel.id == InstallmentModel.policy_id)
            .join(InsurerModel, InsurerModel.id == PolicyModel.insurer_id)
            .where(PendencyModel.id == pendency_id)
        ).first()

    def get_pendency_detail(self, pendency_id: int, today: date) -> PendencyDetail | None:
        row = self._view_by_id(pendency_id)
        if row is None:
            return None
        pendency, installment, policy, insurer = row
        events = self.session.scalars(
            select(PendencyEventModel)
            .where(PendencyEventModel.pendency_id == pendency_id)
            .order_by(PendencyEventModel.created_at.desc(), PendencyEventModel.id.desc())
        ).all()
        return PendencyDetail(
            view=pendency_view_from_models(pendency, installment, policy, insurer, today),
            notes=pendency.notes,
            events=tuple(event_from_model(event) for event in events),
            installment_id=pendency.installment_id,
        )

    def update_pendency(
        self,
        pendency_id: int,
        update: PendencyUpdate,
        note: str,
        now: datetime,
        today: date,
        actor: str = "",
    ) -> PendencyDetail | None:
        pendency = self.session.get(PendencyModel, pendency_id)
        if pendency is None:
            return None
        old_status = WorkflowStatus(pendency.workflow_status)
        changes: list[FieldChange] = []
        diff_field(changes, "workflow_status", old_status, update.workflow_status)
        diff_field(changes, "action", pendency.action, update.action)
        diff_field(changes, "action_date", pendency.action_date, update.action_date)
        diff_field(changes, "new_due_date", pendency.new_due_date, update.new_due_date)
        diff_field(changes, "deadline", pendency.deadline, update.deadline)
        diff_field(changes, "assigned_to", pendency.assigned_to, update.assigned_to)
        diff_field(changes, "notes", pendency.notes, update.notes)
        pendency.workflow_status = update.workflow_status.value
        pendency.action = update.action
        pendency.action_date = update.action_date
        pendency.new_due_date = update.new_due_date
        pendency.deadline = update.deadline
        pendency.assigned_to = update.assigned_to
        pendency.notes = update.notes
        pendency.updated_at = now

        if changes or note:
            self._add_event(
                pendency,
                old_status,
                update.workflow_status,
                treatment_event_note(old_status, update.workflow_status, note),
                now,
                actor=actor,
                changes=changes,
            )

        self.session.commit()
        return self.get_pendency_detail(pendency_id, today)

    def update_status(
        self,
        pendency_id: int,
        status: WorkflowStatus,
        now: datetime,
        today: date,
        note: str = "",
        actor: str = "",
    ) -> PendencyView | None:
        pendency = self.session.get(PendencyModel, pendency_id)
        if pendency is None:
            return None
        old_status = WorkflowStatus(pendency.workflow_status)
        transition = status_change_transition(old_status, status, note)
        if transition is not None:
            self._apply_transition(pendency, transition, now, actor)
            self.session.commit()
        row = self._view_by_id(pendency_id)
        if row is None:
            return None
        pendency_model, installment, policy, insurer = row
        return pendency_view_from_models(pendency_model, installment, policy, insurer, today)

    def mark_overdue(self, today: date, now: datetime, actor: str = "sistema") -> int:
        rows = self.session.scalars(
            select(PendencyModel)
            .join(InstallmentModel, InstallmentModel.id == PendencyModel.installment_id)
            .where(
                PendencyModel.workflow_status.in_(OPEN_VALUES),
                InstallmentModel.due_date < today,
            )
        ).all()
        updated = 0
        for pendency in rows:
            transition = overdue_transition(WorkflowStatus(pendency.workflow_status))
            if transition is None:
                continue
            self._apply_transition(pendency, transition, now, actor)
            updated += 1
        if updated:
            self.session.commit()
        return updated

    def purge_expired(
        self,
        data_cutoff: datetime,
        closed_cutoff: datetime,
    ) -> dict[str, int]:
        """Remove eventos, execuções e pendências fechadas inativas antigas."""
        events = (
            self.session.execute(
                delete(PendencyEventModel).where(PendencyEventModel.created_at < data_cutoff)
            ).rowcount
            or 0
        )
        runs = (
            self.session.execute(
                delete(CollectionRunModel).where(CollectionRunModel.started_at < data_cutoff)
            ).rowcount
            or 0
        )
        removed_pendencies = 0
        closed_values = tuple(status.value for status in CLOSED_STATUSES)
        rows = self.session.execute(
            select(PendencyModel, InstallmentModel)
            .join(InstallmentModel, InstallmentModel.id == PendencyModel.installment_id)
            .where(
                PendencyModel.workflow_status.in_(closed_values),
                PendencyModel.updated_at < closed_cutoff,
                InstallmentModel.is_active.is_(False),
            )
        ).all()
        for pendency, installment in rows:
            policy_id = installment.policy_id
            self.session.delete(pendency)
            self.session.flush()
            installment_id = installment.id
            self.session.delete(installment)
            self.session.flush()
            remaining = self.session.scalar(
                select(func.count(InstallmentModel.id)).where(
                    InstallmentModel.policy_id == policy_id,
                    InstallmentModel.id != installment_id,
                )
            )
            if not remaining:
                policy = self.session.get(PolicyModel, policy_id)
                if policy is not None:
                    self.session.delete(policy)
            removed_pendencies += 1
        if events or runs or removed_pendencies:
            self.session.commit()
        return {
            "events": int(events),
            "runs": int(runs),
            "pendencies": removed_pendencies,
        }
