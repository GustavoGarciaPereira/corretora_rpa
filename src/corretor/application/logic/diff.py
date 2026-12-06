from __future__ import annotations

from collections.abc import Mapping, Sequence

from corretor.domain.entities import FetchWindow, RawInstallment, installment_key
from corretor.domain.enums import (
    REOPENABLE_STATUSES,
    PendencyKind,
    WorkflowStatus,
)

from ..ports import DiffResult, Snapshot


def compute_diff(
    snapshot: Snapshot,
    incoming: Sequence[RawInstallment],
    completed_kinds: frozenset[PendencyKind] | None = None,
    regularization_windows: Mapping[PendencyKind, FetchWindow] | None = None,
) -> DiffResult:
    """Calcula o que é novo, reaberto, ausente e descartado.

    Função pura: não grava nada. O Store aplica o resultado em transação.
    Quando ``completed_kinds`` é informado, apenas os tipos concluídos podem
    ser regularizados por ausência; fonte que falhou ou está desligada não
    apaga pendências que não foram verificadas.

    ``regularization_windows`` limita a regularização ao período verificado por
    tipo. Fora da janela, a pendência é preservada mesmo ausente do snapshot.
    """
    incoming_by_key = {
        installment_key(item.kind, item.policy_number, item.installment_number, item.due_date): item
        for item in incoming
    }

    new: list[RawInstallment] = []
    reopened: list[RawInstallment] = []
    discarded: list[RawInstallment] = []

    for key, item in incoming_by_key.items():
        existing = snapshot.items.get(key)
        if existing is None:
            new.append(item)
            continue
        status = existing.pendency.workflow_status
        if not existing.installment.is_active and status in REOPENABLE_STATUSES:
            reopened.append(item)
        elif not existing.installment.is_active and status is WorkflowStatus.DESCARTADA:
            discarded.append(item)

    windows = regularization_windows or {}
    missing = [
        existing
        for key, existing in snapshot.items.items()
        if existing.installment.is_active
        and key not in incoming_by_key
        and (completed_kinds is None or existing.kind in completed_kinds)
        and (
            existing.kind not in windows
            or windows[existing.kind].contains(existing.installment.due_date)
        )
    ]

    return DiffResult(
        incoming=tuple(incoming_by_key.values()),
        new=tuple(new),
        reopened=tuple(reopened),
        missing=tuple(missing),
        discarded_reappeared=tuple(discarded),
    )
