#!/usr/bin/env python3
"""Cria um banco sintético e determinístico para o E2E do painel no CI.

Não usa dados reais nem portais: cadastra Allianz e Bradesco com parcelas
fictícias, execuções ``SUCCESS`` e datas futuras para manter a fila aberta.
Use sempre com ``DATABASE_URL``/``EVIDENCE_DIR`` temporários.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from corretor.application.logic import compute_diff
from corretor.application.ports import Snapshot
from corretor.domain.entities import RawInstallment
from corretor.domain.enums import PendencyKind, RunOrigin, RunStatus
from corretor.infrastructure.config import Settings
from corretor.infrastructure.container import Container


def _fixtures(today: date) -> dict[str, tuple[str, list[RawInstallment]]]:
    return {
        "allianz": (
            "Allianz Seguros",
            [
                RawInstallment(
                    policy_number="1211-000000000R000000000001/0/000000",
                    insured_name="Cliente Fictício Allianz Um",
                    branch="Auto",
                    installment_number=1,
                    due_date=today + timedelta(days=10),
                    amount_cents=12_345,
                    producer="Ana",
                    external_id="e2e-allianz-1",
                    payment_method="Boleto",
                ),
                RawInstallment(
                    policy_number="1211-000000000R000000000002/0/000000",
                    insured_name="Cliente Fictício Allianz Dois",
                    branch="Auto",
                    installment_number=2,
                    due_date=today + timedelta(days=12),
                    amount_cents=23_456,
                    producer="Beto",
                    external_id="e2e-allianz-2",
                    payment_method="Débito em Conta",
                ),
                RawInstallment(
                    policy_number="1211-000000000R000000000003/0/000000",
                    insured_name="Cliente Fictício Allianz Três",
                    branch="Residencial",
                    installment_number=3,
                    due_date=today + timedelta(days=14),
                    amount_cents=34_567,
                    producer="Ana",
                    external_id="e2e-allianz-3",
                ),
            ],
        ),
        "bradesco": (
            "Bradesco Seguros",
            [
                RawInstallment(
                    policy_number="186-515/55096461/0/1719178",
                    insured_name="Cliente Fictício Bradesco Um",
                    branch="Auto",
                    installment_number=15,
                    due_date=today + timedelta(days=11),
                    amount_cents=32_330,
                    producer="Beto",
                    external_id="e2e-bradesco-1",
                ),
                RawInstallment(
                    policy_number="244-927/113885/0/0",
                    insured_name="Cliente Fictício Bradesco Dois",
                    branch="Vida",
                    installment_number=4,
                    due_date=today + timedelta(days=13),
                    amount_cents=124_828,
                    producer="Cássia",
                    external_id="e2e-bradesco-2",
                ),
            ],
        ),
    }


def seed() -> None:
    container = Container(Settings())
    container.init_db()
    now = datetime.now(UTC).replace(tzinfo=None)
    today = container.clock.today()
    with container.session() as store:
        for slug, (name, items) in _fixtures(today).items():
            if store.get_insurer_by_slug(slug) is not None:
                continue
            insurer = store.create_insurer(slug, name, slug)
            assert insurer.id is not None
            run = store.start_run(insurer.id, now, origin=RunOrigin.SYSTEM.value)
            diff = compute_diff(
                Snapshot(policies={}, items={}),
                items,
                frozenset({PendencyKind.PARCELA}),
            )
            stats = store.apply_diff(
                insurer.id,
                diff,
                now,
                origin=RunOrigin.SYSTEM.value,
            )
            store.finish_run(
                run.id,
                RunStatus.SUCCESS,
                now,
                len(items),
                stats.new_count,
                0,
                "",
                "",
            )
            store.set_insurer_run_times(insurer.id, now, now)
    print("seed E2E concluído")


if __name__ == "__main__":
    seed()
