from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import event

from corretor.application.dto import PendencyFilters
from corretor.application.logic import compute_diff
from corretor.domain.entities import RawInstallment


def raw(number: int, due: date) -> RawInstallment:
    return RawInstallment(
        policy_number="0001",
        insured_name="Cliente Fictício",
        branch="Auto",
        installment_number=number,
        due_date=due,
        amount_cents=10_000,
        producer="Beto",
    )


def count_selects(engine, callback) -> int:
    selects = 0

    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        nonlocal selects
        if statement.lstrip().upper().startswith("SELECT"):
            selects += 1

    event.listen(engine, "before_cursor_execute", before_cursor_execute)
    try:
        callback()
    finally:
        event.remove(engine, "before_cursor_execute", before_cursor_execute)
    return selects


def test_apply_diff_nao_faz_select_por_item(container, store) -> None:
    store.create_insurer("demo", "Seguradora Demo", "demo")
    insurer = store.get_insurer_by_slug("demo")
    assert insurer is not None and insurer.id is not None
    base_due = date(2027, 1, 10)
    collected_at = datetime(2026, 12, 24, 12, 0)

    first_items = [raw(1, base_due)]
    first_diff = compute_diff(store.load_snapshot(insurer.id), first_items)
    store.apply_diff(insurer.id, first_diff, collected_at, origin="teste")

    many_items = [raw(1, base_due)]
    for offset, number in enumerate(range(2, 22), 1):
        many_items.append(raw(number, base_due + timedelta(days=offset)))
    snapshot = store.load_snapshot(insurer.id)
    diff = compute_diff(snapshot, many_items)

    selects = count_selects(
        container.db.engine,
        lambda: store.apply_diff(insurer.id, diff, collected_at, origin="teste"),
    )

    assert selects <= 2, f"apply_diff executou {selects} SELECTs para {len(diff.incoming)} itens"
    assert len(store.list_pendencies(PendencyFilters(), date(2026, 12, 24))) == len(many_items)
