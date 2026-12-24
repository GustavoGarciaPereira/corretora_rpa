from __future__ import annotations

from datetime import date, datetime

from corretor.application.logic import (
    diff_field,
    discarded_reappearance_transition,
    initial_detection_transition,
    overdue_transition,
    regularization_transition,
    reopening_transition,
    status_change_transition,
    treatment_event_note,
)
from corretor.domain.entities import FieldChange
from corretor.domain.enums import WorkflowStatus

COLLECTED_AT = datetime(2026, 11, 6, 12, 0)


def test_deteccao_inicial_cria_evento_de_coleta() -> None:
    transition = initial_detection_transition()

    assert transition.from_status is None
    assert transition.to_status is WorkflowStatus.DETECTADA
    assert transition.note == "Coleta inicial"
    assert transition.changes_status is True
    assert [(c.field, c.before, c.after) for c in transition.changes] == [
        ("workflow_status", "", "DETECTADA")
    ]


def test_reabertura_so_para_status_reabriveis() -> None:
    reopened = reopening_transition(WorkflowStatus.REGULARIZADA)
    assert reopened is not None
    assert reopened.to_status is WorkflowStatus.DETECTADA
    assert reopened.note == "Reapareceu na coleta"
    assert reopened.changes == (FieldChange("workflow_status", "REGULARIZADA", "DETECTADA"),)

    vencida = reopening_transition(WorkflowStatus.VENCIDA)
    assert vencida is not None
    assert vencida.from_status is WorkflowStatus.VENCIDA

    assert reopening_transition(WorkflowStatus.DETECTADA) is None


def test_reaparecimento_apos_descarte_so_registra_evento() -> None:
    transition = discarded_reappearance_transition(WorkflowStatus.DESCARTADA)
    assert transition is not None
    assert transition.from_status is WorkflowStatus.DESCARTADA
    assert transition.to_status is WorkflowStatus.DESCARTADA
    assert transition.changes_status is False
    assert transition.note == "Reapareceu após descarte; revisar manualmente"

    assert discarded_reappearance_transition(WorkflowStatus.REGULARIZADA) is None


def test_regularizacao_por_ausencia_so_em_status_aberto() -> None:
    transition = regularization_transition(WorkflowStatus.EM_ANALISE, COLLECTED_AT)
    assert transition is not None
    assert transition.to_status is WorkflowStatus.REGULARIZADA
    assert transition.note == "Não consta na coleta de 06/11/2026"
    assert transition.changes == (FieldChange("workflow_status", "EM_ANALISE", "REGULARIZADA"),)

    for status in (
        WorkflowStatus.REGULARIZADA,
        WorkflowStatus.VENCIDA,
        WorkflowStatus.DESCARTADA,
    ):
        assert regularization_transition(status, COLLECTED_AT) is None


def test_vencimento_so_para_status_aberto() -> None:
    transition = overdue_transition(WorkflowStatus.AVISADA)
    assert transition is not None
    assert transition.to_status is WorkflowStatus.VENCIDA
    assert transition.note == "Vencimento ultrapassado"
    assert transition.changes == (FieldChange("workflow_status", "AVISADA", "VENCIDA"),)

    assert overdue_transition(WorkflowStatus.VENCIDA) is None
    assert overdue_transition(WorkflowStatus.DESCARTADA) is None


def test_mudanca_manual_de_status_gera_nota_padrao_e_none_quando_igual() -> None:
    assert status_change_transition(WorkflowStatus.DETECTADA, WorkflowStatus.DETECTADA) is None

    transition = status_change_transition(WorkflowStatus.DETECTADA, WorkflowStatus.EM_ANALISE)
    assert transition is not None
    assert transition.note == "Status alterado de Detectada para Em análise"
    assert transition.changes == (FieldChange("workflow_status", "DETECTADA", "EM_ANALISE"),)

    custom = status_change_transition(
        WorkflowStatus.DETECTADA,
        WorkflowStatus.DESCARTADA,
        note="Duplicada",
    )
    assert custom is not None
    assert custom.note == "Duplicada"


def test_nota_de_tratamento_usa_padrao_conforme_mudanca_de_status() -> None:
    assert treatment_event_note(WorkflowStatus.DETECTADA, WorkflowStatus.DETECTADA, "") == (
        "Tratamento atualizado"
    )
    assert treatment_event_note(WorkflowStatus.DETECTADA, WorkflowStatus.DETECTADA, "Nota") == (
        "Nota"
    )
    assert treatment_event_note(WorkflowStatus.DETECTADA, WorkflowStatus.EM_ANALISE, "") == (
        "Status alterado de Detectada para Em análise"
    )


def test_diff_field_registra_apenas_mudancas_e_formata_valores() -> None:
    changes: list[FieldChange] = []
    diff_field(changes, "deadline", None, None)
    diff_field(changes, "deadline", date(2026, 11, 10), date(2026, 11, 12))
    diff_field(changes, "workflow_status", WorkflowStatus.DETECTADA, WorkflowStatus.VENCIDA)

    assert [(c.field, c.before, c.after) for c in changes] == [
        ("deadline", "2026-11-10", "2026-11-12"),
        ("workflow_status", "DETECTADA", "VENCIDA"),
    ]
