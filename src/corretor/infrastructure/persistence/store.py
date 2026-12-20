from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date, datetime, timedelta

from sqlalchemy import delete, false, func, or_, select
from sqlalchemy.orm import Session

from corretor.application.dto import (
    ACTION_FILTER,
    OPEN_FILTER,
    OVERDUE_FILTER,
    SEM_PRODUTOR,
    InsurerHealth,
    PendencyDetail,
    PendencyFilters,
    PendencyUpdate,
    PendencyView,
    RunFilters,
    RunView,
    Summary,
)
from corretor.application.ports import (
    ApplyStats,
    DiffResult,
    ExistingInstallment,
    Snapshot,
)
from corretor.domain.entities import (
    CollectionRun,
    FieldChange,
    Installment,
    Insurer,
    Pendency,
    PendencyEvent,
    Policy,
    installment_key,
)
from corretor.domain.enums import (
    CLOSED_STATUSES,
    OPEN_STATUSES,
    PendencyKind,
    RunStatus,
    WorkflowStatus,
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


def _insurer(model: InsurerModel) -> Insurer:
    return Insurer(
        id=model.id,
        slug=model.slug,
        name=model.name,
        adapter=model.adapter,
        active=model.active,
        last_run_at=model.last_run_at,
        last_success_at=model.last_success_at,
    )


def _policy(model: PolicyModel) -> Policy:
    return Policy(
        id=model.id,
        insurer_id=model.insurer_id,
        policy_number=model.policy_number,
        insured_name=model.insured_name,
        branch=model.branch,
        producer=model.producer,
        kind=PendencyKind(model.kind),
    )


def _installment(model: InstallmentModel) -> Installment:
    return Installment(
        id=model.id,
        policy_id=model.policy_id,
        number=model.number,
        due_date=model.due_date,
        amount_cents=model.amount_cents,
        boleto_url=model.boleto_url,
        boleto_code=model.boleto_code,
        external_id=model.external_id,
        alerts=model.alerts,
        payment_method=model.payment_method,
        adjusted_vigency=model.adjusted_vigency,
        insurer_status=model.insurer_status,
        is_active=model.is_active,
        first_seen_at=model.first_seen_at,
        last_seen_at=model.last_seen_at,
    )


def _pendency(model: PendencyModel) -> Pendency:
    return Pendency(
        id=model.id,
        installment_id=model.installment_id,
        workflow_status=WorkflowStatus(model.workflow_status),
        action=model.action,
        action_date=model.action_date,
        new_due_date=model.new_due_date,
        deadline=model.deadline,
        assigned_to=model.assigned_to,
        notes=model.notes,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _event(model: PendencyEventModel) -> PendencyEvent:
    changes: list[FieldChange] = []
    if model.changes:
        try:
            raw = json.loads(model.changes)
        except ValueError:
            raw = []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    changes.append(
                        FieldChange(
                            field=str(item.get("field", "")),
                            before=str(item.get("before", "")),
                            after=str(item.get("after", "")),
                        )
                    )
    return PendencyEvent(
        id=model.id,
        pendency_id=model.pendency_id,
        from_status=WorkflowStatus(model.from_status) if model.from_status else None,
        to_status=WorkflowStatus(model.to_status),
        note=model.note,
        created_at=model.created_at,
        actor=model.actor,
        changes=tuple(changes),
    )


def _serialize_changes(changes: Sequence[FieldChange]) -> str:
    if not changes:
        return ""
    return json.dumps(
        [
            {"field": change.field, "before": change.before, "after": change.after}
            for change in changes
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _text_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if hasattr(value, "value"):
        return str(value.value)
    return str(value)


def _diff_field(changes: list[FieldChange], field: str, before: object, after: object) -> None:
    if before != after:
        changes.append(FieldChange(field, _text_value(before), _text_value(after)))


def _run(model: CollectionRunModel) -> CollectionRun:
    return CollectionRun(
        id=model.id,
        insurer_id=model.insurer_id,
        status=RunStatus(model.status),
        started_at=model.started_at,
        finished_at=model.finished_at,
        items_found=model.items_found,
        new_count=model.new_count,
        resolved_count=model.resolved_count,
        error=model.error,
        evidence_path=model.evidence_path,
        origin=model.origin,
    )


def _view(
    pendency: PendencyModel,
    installment: InstallmentModel,
    policy: PolicyModel,
    insurer: InsurerModel,
    today: date,
) -> PendencyView:
    return PendencyView(
        id=pendency.id,
        insurer_id=insurer.id,
        insurer_name=insurer.name,
        insurer_slug=insurer.slug,
        kind=PendencyKind(policy.kind),
        policy_id=policy.id,
        insured_name=policy.insured_name,
        policy_number=policy.policy_number,
        branch=policy.branch,
        installment_number=installment.number,
        due_date=installment.due_date,
        amount_cents=installment.amount_cents,
        boleto_url=installment.boleto_url,
        boleto_code=installment.boleto_code,
        external_id=installment.external_id,
        alerts=installment.alerts,
        payment_method=installment.payment_method,
        adjusted_vigency=installment.adjusted_vigency,
        insurer_status=installment.insurer_status,
        workflow_status=WorkflowStatus(pendency.workflow_status),
        action=pendency.action,
        action_date=pendency.action_date,
        new_due_date=pendency.new_due_date,
        deadline=pendency.deadline,
        assigned_to=pendency.assigned_to,
        producer=policy.producer,
        today=today,
    )


class SqlAlchemyStore:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_insurer_by_slug(self, slug: str) -> Insurer | None:
        model = self.session.scalar(select(InsurerModel).where(InsurerModel.slug == slug))
        return _insurer(model) if model else None

    def list_insurers(self) -> list[Insurer]:
        models = self.session.scalars(select(InsurerModel).order_by(InsurerModel.name)).all()
        return [_insurer(model) for model in models]

    def list_active_insurers(self) -> list[Insurer]:
        models = self.session.scalars(
            select(InsurerModel).where(InsurerModel.active.is_(True)).order_by(InsurerModel.name)
        ).all()
        return [_insurer(model) for model in models]

    def list_producers(self) -> list[str]:
        values = self.session.scalars(select(PolicyModel.producer).distinct()).all()
        return sorted({(value or "").strip() for value in values}, key=str.casefold)

    def create_insurer(self, slug: str, name: str, adapter: str, active: bool = True) -> Insurer:
        existing = self.session.scalar(select(InsurerModel).where(InsurerModel.slug == slug))
        if existing is not None:
            return _insurer(existing)
        model = InsurerModel(slug=slug, name=name, adapter=adapter, active=active)
        self.session.add(model)
        self.session.commit()
        return _insurer(model)

    def start_run(self, insurer_id: int, started_at: datetime, origin: str = "") -> CollectionRun:
        model = CollectionRunModel(
            insurer_id=insurer_id,
            status=RunStatus.RUNNING.value,
            started_at=started_at,
            origin=origin,
        )
        self.session.add(model)
        self.session.commit()
        return _run(model)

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

    def set_insurer_run_times(
        self, insurer_id: int, last_run_at: datetime, last_success_at: datetime | None
    ) -> None:
        model = self.session.get(InsurerModel, insurer_id)
        if model is None:
            return
        model.last_run_at = last_run_at
        if last_success_at is not None:
            model.last_success_at = last_success_at
        self.session.commit()

    def fail_running_runs(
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

    def load_snapshot(self, insurer_id: int) -> Snapshot:
        policies = self.session.scalars(
            select(PolicyModel).where(PolicyModel.insurer_id == insurer_id)
        ).all()
        policy_map = {
            (PendencyKind(model.kind), model.policy_number): _policy(model) for model in policies
        }

        rows = self.session.execute(
            select(PolicyModel, InstallmentModel, PendencyModel)
            .join(InstallmentModel, InstallmentModel.policy_id == PolicyModel.id)
            .join(PendencyModel, PendencyModel.installment_id == InstallmentModel.id)
            .where(PolicyModel.insurer_id == insurer_id)
        ).all()

        items: dict[tuple[PendencyKind, str, int, date], ExistingInstallment] = {}
        for policy_model, installment_model, pendency_model in rows:
            policy = _policy(policy_model)
            installment = _installment(installment_model)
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
                pendency=_pendency(pendency_model),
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
                    self.session.flush()
                    policies[policy_key] = policy_model
                else:
                    policy_model.kind = item.kind.value
                    policy_model.insured_name = item.insured_name
                    policy_model.branch = item.branch
                    policy_model.producer = item.producer

                installment_model = self.session.scalar(
                    select(InstallmentModel).where(
                        InstallmentModel.policy_id == policy_model.id,
                        InstallmentModel.number == item.installment_number,
                        InstallmentModel.due_date == item.due_date,
                    )
                )
                if installment_model is None:
                    installment_model = InstallmentModel(
                        policy_id=policy_model.id,
                        number=item.installment_number,
                        due_date=item.due_date,
                        amount_cents=item.amount_cents,
                        first_seen_at=collected_at,
                        last_seen_at=collected_at,
                        is_active=True,
                    )
                    self.session.add(installment_model)
                    self.session.flush()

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

                pendency_model = self.session.scalar(
                    select(PendencyModel).where(
                        PendencyModel.installment_id == installment_model.id
                    )
                )
                key = installment_key(
                    item.kind, item.policy_number, item.installment_number, item.due_date
                )

                if pendency_model is None:
                    pendency_model = PendencyModel(
                        installment_id=installment_model.id,
                        workflow_status=WorkflowStatus.DETECTADA.value,
                        deadline=item.deadline,
                        assigned_to=item.producer,
                        created_at=collected_at,
                        updated_at=collected_at,
                    )
                    self.session.add(pendency_model)
                    self.session.flush()
                    self._add_event(
                        pendency_model.id,
                        None,
                        WorkflowStatus.DETECTADA,
                        "Coleta inicial",
                        collected_at,
                        actor=actor,
                        changes=(
                            FieldChange("workflow_status", "", WorkflowStatus.DETECTADA.value),
                        ),
                    )
                elif key in reopened_keys:
                    old_status = WorkflowStatus(pendency_model.workflow_status)
                    pendency_model.workflow_status = WorkflowStatus.DETECTADA.value
                    pendency_model.updated_at = collected_at
                    if pendency_model.deadline is None:
                        pendency_model.deadline = item.deadline
                    self._add_event(
                        pendency_model.id,
                        old_status,
                        WorkflowStatus.DETECTADA,
                        "Reapareceu na coleta",
                        collected_at,
                        actor=actor,
                        changes=(
                            FieldChange(
                                "workflow_status", old_status.value, WorkflowStatus.DETECTADA.value
                            ),
                        ),
                    )
                elif key in discarded_keys:
                    status = WorkflowStatus(pendency_model.workflow_status)
                    self._add_event(
                        pendency_model.id,
                        status,
                        status,
                        "Reapareceu após descarte; revisar manualmente",
                        collected_at,
                        actor=actor,
                    )
                else:
                    if pendency_model.deadline is None and item.deadline is not None:
                        pendency_model.deadline = item.deadline
                    if not pendency_model.assigned_to and item.producer:
                        pendency_model.assigned_to = item.producer

            for existing in diff.missing:
                if existing.installment.id is None or existing.pendency.id is None:
                    continue
                installment_model = self.session.get(InstallmentModel, existing.installment.id)
                if installment_model is None:
                    continue
                installment_model.is_active = False
                pendency_model = self.session.get(PendencyModel, existing.pendency.id)
                if pendency_model is None:
                    continue
                status = WorkflowStatus(pendency_model.workflow_status)
                if status.is_open:
                    pendency_model.workflow_status = WorkflowStatus.REGULARIZADA.value
                    pendency_model.updated_at = collected_at
                    self._add_event(
                        pendency_model.id,
                        status,
                        WorkflowStatus.REGULARIZADA,
                        f"Não consta na coleta de {collected_at:%d/%m/%Y}",
                        collected_at,
                        actor=actor,
                        changes=(
                            FieldChange(
                                "workflow_status",
                                status.value,
                                WorkflowStatus.REGULARIZADA.value,
                            ),
                        ),
                    )

            self.session.commit()
        except Exception:
            self.session.rollback()
            raise

        return ApplyStats(
            new_count=len(diff.new),
            resolved_count=diff.resolved_count,
        )

    def _add_event(
        self,
        pendency_id: int,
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
                pendency_id=pendency_id,
                from_status=from_status.value if from_status else None,
                to_status=to_status.value,
                note=note,
                actor=actor,
                changes=_serialize_changes(changes),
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
            _view(pendency, installment, policy, insurer, today)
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
        stale_before: datetime,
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

    def _view_by_id(self, pendency_id: int, today: date):
        return self.session.execute(
            select(PendencyModel, InstallmentModel, PolicyModel, InsurerModel)
            .join(InstallmentModel, InstallmentModel.id == PendencyModel.installment_id)
            .join(PolicyModel, PolicyModel.id == InstallmentModel.policy_id)
            .join(InsurerModel, InsurerModel.id == PolicyModel.insurer_id)
            .where(PendencyModel.id == pendency_id)
        ).first()

    def get_pendency_detail(self, pendency_id: int, today: date) -> PendencyDetail | None:
        row = self._view_by_id(pendency_id, today)
        if row is None:
            return None
        pendency, installment, policy, insurer = row
        events = self.session.scalars(
            select(PendencyEventModel)
            .where(PendencyEventModel.pendency_id == pendency_id)
            .order_by(PendencyEventModel.created_at.desc(), PendencyEventModel.id.desc())
        ).all()
        return PendencyDetail(
            view=_view(pendency, installment, policy, insurer, today),
            notes=pendency.notes,
            events=tuple(_event(event) for event in events),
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
        _diff_field(changes, "workflow_status", old_status, update.workflow_status)
        _diff_field(changes, "action", pendency.action, update.action)
        _diff_field(changes, "action_date", pendency.action_date, update.action_date)
        _diff_field(changes, "new_due_date", pendency.new_due_date, update.new_due_date)
        _diff_field(changes, "deadline", pendency.deadline, update.deadline)
        _diff_field(changes, "assigned_to", pendency.assigned_to, update.assigned_to)
        _diff_field(changes, "notes", pendency.notes, update.notes)
        changed = bool(changes)
        pendency.workflow_status = update.workflow_status.value
        pendency.action = update.action
        pendency.action_date = update.action_date
        pendency.new_due_date = update.new_due_date
        pendency.deadline = update.deadline
        pendency.assigned_to = update.assigned_to
        pendency.notes = update.notes
        pendency.updated_at = now

        if old_status is not update.workflow_status:
            event_note = note or (
                f"Status alterado de {old_status.label} para {update.workflow_status.label}"
            )
            self._add_event(
                pendency.id,
                old_status,
                update.workflow_status,
                event_note,
                now,
                actor=actor,
                changes=changes,
            )
        elif changed or note:
            self._add_event(
                pendency.id,
                old_status,
                update.workflow_status,
                note or "Tratamento atualizado",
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
        if old_status is not status:
            pendency.workflow_status = status.value
            pendency.updated_at = now
            self._add_event(
                pendency.id,
                old_status,
                status,
                note or f"Status alterado de {old_status.label} para {status.label}",
                now,
                actor=actor,
                changes=(FieldChange("workflow_status", old_status.value, status.value),),
            )
            self.session.commit()
        row = self._view_by_id(pendency_id, today)
        if row is None:
            return None
        pendency_model, installment, policy, insurer = row
        return _view(pendency_model, installment, policy, insurer, today)

    def mark_overdue(self, today: date, now: datetime, actor: str = "sistema") -> int:
        rows = self.session.execute(
            select(PendencyModel, InstallmentModel)
            .join(InstallmentModel, InstallmentModel.id == PendencyModel.installment_id)
            .where(
                PendencyModel.workflow_status.in_(OPEN_VALUES),
                InstallmentModel.due_date < today,
            )
        ).all()
        for pendency, _installment in rows:
            old_status = WorkflowStatus(pendency.workflow_status)
            pendency.workflow_status = WorkflowStatus.VENCIDA.value
            pendency.updated_at = now
            self._add_event(
                pendency.id,
                old_status,
                WorkflowStatus.VENCIDA,
                "Vencimento ultrapassado",
                now,
                actor=actor,
                changes=(
                    FieldChange("workflow_status", old_status.value, WorkflowStatus.VENCIDA.value),
                ),
            )
        if rows:
            self.session.commit()
        return len(rows)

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

    def list_runs(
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
        return [
            RunView(
                id=run.id,
                insurer_name=insurer.name,
                status=RunStatus(run.status),
                started_at=run.started_at,
                finished_at=run.finished_at,
                items_found=run.items_found,
                new_count=run.new_count,
                resolved_count=run.resolved_count,
                error=run.error,
                evidence_path=run.evidence_path,
                origin=run.origin,
            )
            for run, insurer in rows
        ]

    def count_runs(self, filters: RunFilters | None = None) -> int:
        statement = select(func.count(CollectionRunModel.id)).join(
            InsurerModel, InsurerModel.id == CollectionRunModel.insurer_id
        )
        conditions = _run_conditions(filters)
        if conditions:
            statement = statement.where(*conditions)
        return int(self.session.scalar(statement) or 0)

    def list_insurer_health(self, stale_before: datetime) -> list[InsurerHealth]:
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
