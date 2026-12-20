from __future__ import annotations

from corretor.application.dto import PendencyFilters, PendencyUpdate
from corretor.domain.enums import WorkflowStatus


def _first_target(container, store):
    views = store.list_pendencies(PendencyFilters(), container.clock.today())
    assert views
    return views[0]


def test_update_registra_ator_e_diff_dos_campos(container, store) -> None:
    container.seed_demo()
    target = _first_target(container, store)
    service = container.pendency_service(store)

    detail = service.update(
        target.id,
        PendencyUpdate(
            workflow_status=WorkflowStatus.EM_ANALISE,
            action="Ligar para o cliente",
            action_date=target.action_date,
            new_due_date=target.new_due_date,
            deadline=target.deadline,
            assigned_to=target.assigned_to,
            notes="Cliente pediu prazo",
        ),
        note="Em tratamento",
        actor="Operadora Ana",
    )

    event = detail.events[0]
    assert event.actor == "Operadora Ana"
    assert event.note == "Em tratamento"
    changes = {change.field: (change.before, change.after) for change in event.changes}
    assert changes["workflow_status"] == ("DETECTADA", "EM_ANALISE")
    assert changes["action"] == ("", "Ligar para o cliente")
    assert changes["notes"] == ("", "Cliente pediu prazo")
    assert "deadline" not in changes


def test_status_inline_registra_ator_e_diff(container, store) -> None:
    container.seed_demo()
    target = _first_target(container, store)

    container.pendency_service(store).update_status(
        target.id,
        WorkflowStatus.EM_ANALISE,
        note="Revisão",
        actor="Operador Local",
    )
    detail = store.get_pendency_detail(target.id, container.clock.today())
    assert detail is not None
    event = detail.events[0]
    assert event.actor == "Operador Local"
    assert [(c.field, c.before, c.after) for c in event.changes] == [
        ("workflow_status", "DETECTADA", "EM_ANALISE")
    ]


def test_coleta_registra_origem_no_run_e_ator_no_evento(container, store) -> None:
    from corretor.application.dto import PendencyFilters

    container.seed_demo()
    assert store.list_runs(1)[0].origin == "system"
    views = store.list_pendencies(PendencyFilters(), container.clock.today())
    detail = store.get_pendency_detail(views[0].id, container.clock.today())
    assert detail is not None
    assert detail.events[-1].actor == "coleta:system"
