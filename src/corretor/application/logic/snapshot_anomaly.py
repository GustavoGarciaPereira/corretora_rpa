from __future__ import annotations

from collections.abc import Mapping, Sequence

from corretor.domain.entities import FetchWindow, RawInstallment
from corretor.domain.enums import PendencyKind

from ..ports import Snapshot

AnomalyMap = dict[PendencyKind, tuple[int, int]]


def detect_snapshot_anomaly(
    snapshot: Snapshot,
    incoming: Sequence[RawInstallment],
    completed_kinds: frozenset[PendencyKind],
    regularization_windows: Mapping[PendencyKind, FetchWindow] | None = None,
    *,
    min_items: int = 4,
    drop_ratio: float = 0.5,
) -> AnomalyMap:
    """Detecta queda abrupta no snapshot por tipo concluído.

    Retorna ``{kind: (itens_ativos_anteriores, itens_recebidos)}`` quando o
    total recebido cai abaixo de ``drop_ratio`` do total ativo elegível. O
    cálculo é conservador para evitar regularização em massa por falha ou bug
    de adapter; ``kind`` ausente do resultado segue o fluxo normal.
    """
    if min_items <= 0 or drop_ratio <= 0:
        return {}
    windows = regularization_windows or {}
    anomalies: AnomalyMap = {}
    for kind in completed_kinds:
        window = windows.get(kind)
        previous = sum(
            1
            for existing in snapshot.items.values()
            if existing.installment.is_active
            and existing.kind is kind
            and (window is None or window.contains(existing.installment.due_date))
        )
        if previous < min_items:
            continue
        current = sum(
            1
            for item in incoming
            if item.kind is kind and (window is None or window.contains(item.due_date))
        )
        if current < previous * drop_ratio:
            anomalies[kind] = (previous, current)
    return anomalies


def format_snapshot_anomaly(anomalies: AnomalyMap) -> str:
    details: list[str] = []
    for kind, (previous, current) in sorted(anomalies.items(), key=lambda pair: pair[0].value):
        drop = round((1 - current / previous) * 100)
        details.append(f"{kind.value}: {previous} → {current} ({drop}% de queda)")
    return (
        "possível anomalia no snapshot ("
        + "; ".join(details)
        + "); regularização automática bloqueada"
    )
