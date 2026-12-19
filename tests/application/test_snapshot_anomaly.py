from __future__ import annotations

from datetime import date

from corretor.application.logic import (
    detect_snapshot_anomaly,
    format_snapshot_anomaly,
)
from corretor.application.ports import ExistingInstallment, Snapshot
from corretor.domain.entities import FetchWindow, Installment, Pendency, RawInstallment
from corretor.domain.enums import PendencyKind, WorkflowStatus


def make_raw(
    number: int,
    *,
    kind: PendencyKind = PendencyKind.PARCELA,
    due: date = date(2026, 11, 10),
) -> RawInstallment:
    return RawInstallment(
        policy_number=f"POL-{number}",
        insured_name="Cliente Fictício",
        branch="Auto",
        installment_number=number,
        due_date=due,
        amount_cents=10_000,
        kind=kind,
    )


def make_snapshot(
    count: int,
    *,
    kind: PendencyKind = PendencyKind.PARCELA,
    due: date = date(2026, 11, 10),
    active: bool = True,
) -> Snapshot:
    items: dict[tuple[PendencyKind, str, int, date], ExistingInstallment] = {}
    for index in range(1, count + 1):
        policy_number = f"POL-{index}"
        installment = Installment(
            id=index,
            policy_id=index,
            number=index,
            due_date=due,
            amount_cents=10_000,
            is_active=active,
        )
        pendency = Pendency(
            id=index,
            installment_id=index,
            workflow_status=WorkflowStatus.DETECTADA,
        )
        existing = ExistingInstallment(
            kind=kind,
            policy_number=policy_number,
            installment=installment,
            pendency=pendency,
        )
        items[(kind, policy_number, index, due)] = existing
    return Snapshot(policies={}, items=items)


def test_queda_abrupta_acima_de_metade_e_anomalia() -> None:
    snapshot = make_snapshot(4)

    anomalies = detect_snapshot_anomaly(
        snapshot,
        [make_raw(1)],
        frozenset({PendencyKind.PARCELA}),
    )

    assert anomalies == {PendencyKind.PARCELA: (4, 1)}
    message = format_snapshot_anomaly(anomalies)
    assert "PARCELA: 4 → 1 (75% de queda)" in message
    assert "regularização automática bloqueada" in message


def test_queda_de_exatamente_metade_nao_dispara_anomalia() -> None:
    snapshot = make_snapshot(4)

    anomalies = detect_snapshot_anomaly(
        snapshot,
        [make_raw(1), make_raw(2)],
        frozenset({PendencyKind.PARCELA}),
    )

    assert anomalies == {}


def test_base_pequena_nao_dispara_anomalia() -> None:
    snapshot = make_snapshot(3)

    anomalies = detect_snapshot_anomaly(
        snapshot,
        [],
        frozenset({PendencyKind.PARCELA}),
    )

    assert anomalies == {}


def test_tipo_nao_concluido_nao_entra_na_anomalia() -> None:
    snapshot = make_snapshot(6, kind=PendencyKind.PARCELA)

    anomalies = detect_snapshot_anomaly(
        snapshot,
        [],
        frozenset({PendencyKind.PROPOSTA}),
    )

    assert anomalies == {}


def test_janela_limita_base_e_contagem_da_anomalia() -> None:
    window = FetchWindow(date(2026, 9, 7), date(2026, 12, 6))
    snapshot = make_snapshot(4, due=date(2026, 1, 1))
    snapshot.items.update(
        make_snapshot(4, due=date(2026, 11, 10)).items,
    )

    anomalies = detect_snapshot_anomaly(
        snapshot,
        [make_raw(1, due=date(2026, 11, 10))],
        frozenset({PendencyKind.PARCELA}),
        {PendencyKind.PARCELA: window},
    )

    assert anomalies == {PendencyKind.PARCELA: (4, 1)}
