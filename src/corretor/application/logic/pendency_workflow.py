"""Regras puras do fluxo de pendências e dos eventos de auditoria.

O store apenas persiste o que estas funções decidem: qual status aplicar,
quando reabrir/regularizar/vencer e qual evento registrar. Manter as regras
aqui evita que a infraestrutura decida regra de negócio.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from corretor.domain.entities import FieldChange
from corretor.domain.enums import REOPENABLE_STATUSES, WorkflowStatus


@dataclass(frozen=True, slots=True)
class StatusTransition:
    from_status: WorkflowStatus | None
    to_status: WorkflowStatus
    note: str
    changes: tuple[FieldChange, ...] = ()

    @property
    def changes_status(self) -> bool:
        return self.from_status is not self.to_status


def text_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if hasattr(value, "value"):
        return str(value.value)
    return str(value)


def diff_field(changes: list[FieldChange], field: str, before: object, after: object) -> None:
    if before != after:
        changes.append(FieldChange(field, text_value(before), text_value(after)))


def status_change_note(current: WorkflowStatus, target: WorkflowStatus) -> str:
    return f"Status alterado de {current.label} para {target.label}"


def treatment_event_note(
    current: WorkflowStatus,
    target: WorkflowStatus,
    note: str,
) -> str:
    if current is not target:
        return note or status_change_note(current, target)
    return note or "Tratamento atualizado"


def initial_detection_transition() -> StatusTransition:
    return StatusTransition(
        from_status=None,
        to_status=WorkflowStatus.DETECTADA,
        note="Coleta inicial",
        changes=(FieldChange("workflow_status", "", WorkflowStatus.DETECTADA.value),),
    )


def reopening_transition(current: WorkflowStatus) -> StatusTransition | None:
    if current not in REOPENABLE_STATUSES:
        return None
    return StatusTransition(
        from_status=current,
        to_status=WorkflowStatus.DETECTADA,
        note="Reapareceu na coleta",
        changes=(FieldChange("workflow_status", current.value, WorkflowStatus.DETECTADA.value),),
    )


def discarded_reappearance_transition(current: WorkflowStatus) -> StatusTransition | None:
    if current is not WorkflowStatus.DESCARTADA:
        return None
    return StatusTransition(
        from_status=current,
        to_status=current,
        note="Reapareceu após descarte; revisar manualmente",
    )


def regularization_transition(
    current: WorkflowStatus,
    collected_at: datetime,
) -> StatusTransition | None:
    if not current.is_open:
        return None
    return StatusTransition(
        from_status=current,
        to_status=WorkflowStatus.REGULARIZADA,
        note=f"Não consta na coleta de {collected_at:%d/%m/%Y}",
        changes=(FieldChange("workflow_status", current.value, WorkflowStatus.REGULARIZADA.value),),
    )


def overdue_transition(current: WorkflowStatus) -> StatusTransition | None:
    if not current.is_open:
        return None
    return StatusTransition(
        from_status=current,
        to_status=WorkflowStatus.VENCIDA,
        note="Vencimento ultrapassado",
        changes=(FieldChange("workflow_status", current.value, WorkflowStatus.VENCIDA.value),),
    )


def status_change_transition(
    current: WorkflowStatus,
    target: WorkflowStatus,
    note: str = "",
) -> StatusTransition | None:
    if current is target:
        return None
    return StatusTransition(
        from_status=current,
        to_status=target,
        note=note or status_change_note(current, target),
        changes=(FieldChange("workflow_status", current.value, target.value),),
    )
