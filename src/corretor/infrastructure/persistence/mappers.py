"""Conversão entre models ORM e entidades/DTOs da aplicação."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date

from corretor.application.dto import PendencyView, RunView
from corretor.domain.entities import (
    CollectionRun,
    FieldChange,
    Installment,
    Insurer,
    Pendency,
    PendencyEvent,
    Policy,
)
from corretor.domain.enums import PendencyKind, RunStatus, WorkflowStatus

from .models import (
    CollectionRunModel,
    InstallmentModel,
    InsurerModel,
    PendencyEventModel,
    PendencyModel,
    PolicyModel,
)


def serialize_changes(changes: Sequence[FieldChange]) -> str:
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


def insurer_from_model(model: InsurerModel) -> Insurer:
    return Insurer(
        id=model.id,
        slug=model.slug,
        name=model.name,
        adapter=model.adapter,
        active=model.active,
        last_run_at=model.last_run_at,
        last_success_at=model.last_success_at,
    )


def policy_from_model(model: PolicyModel) -> Policy:
    return Policy(
        id=model.id,
        insurer_id=model.insurer_id,
        policy_number=model.policy_number,
        insured_name=model.insured_name,
        branch=model.branch,
        producer=model.producer,
        kind=PendencyKind(model.kind),
    )


def installment_from_model(model: InstallmentModel) -> Installment:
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


def pendency_from_model(model: PendencyModel) -> Pendency:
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


def event_from_model(model: PendencyEventModel) -> PendencyEvent:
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


def run_from_model(model: CollectionRunModel) -> CollectionRun:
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


def run_view_from_models(run: CollectionRunModel, insurer: InsurerModel) -> RunView:
    return RunView(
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


def pendency_view_from_models(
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
