from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from corretor.application.dto import PendencyUpdate
from corretor.domain.enums import CLOSED_STATUSES, WorkflowStatus
from corretor.domain.errors import NotFoundError
from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..dependencies import get_container, get_store, get_templates
from .common import parse_optional_date, parse_status

router = APIRouter()

CHANGE_LABELS = {
    "workflow_status": "Status",
    "action": "Ação",
    "action_date": "Data da ação",
    "new_due_date": "Novo vencimento",
    "deadline": "Data limite",
    "assigned_to": "Responsável",
    "notes": "Observações",
}


def _render_detail(
    request: Request,
    templates: Jinja2Templates,
    detail_data,
    *,
    saved: bool = False,
    form_error: str = "",
    form_values: dict[str, str] | None = None,
):
    return templates.TemplateResponse(
        request=request,
        name="detail.html",
        context={
            "request": request,
            "detail": detail_data,
            "statuses": list(WorkflowStatus),
            "saved": saved,
            "form_error": form_error,
            "form_values": form_values,
            "change_labels": CHANGE_LABELS,
        },
    )


@router.get("/pendencies/{pendency_id}", response_class=HTMLResponse)
def detail(
    pendency_id: int,
    request: Request,
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    detail_data = store.get_pendency_detail(pendency_id, container.clock.today())
    if detail_data is None:
        raise HTTPException(status_code=404, detail="Pendência não encontrada")
    return _render_detail(
        request,
        templates,
        detail_data,
        saved=request.query_params.get("saved") == "1",
    )


@router.post("/pendencies/{pendency_id}")
def update(
    pendency_id: int,
    request: Request,
    workflow_status: str = Form(...),
    action: str = Form(""),
    action_date: str = Form(""),
    new_due_date: str = Form(""),
    deadline: str = Form(""),
    assigned_to: str = Form(""),
    notes: str = Form(""),
    change_reason: str = Form(""),
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    form_values = {
        "workflow_status": workflow_status,
        "action": action,
        "action_date": action_date,
        "new_due_date": new_due_date,
        "deadline": deadline,
        "assigned_to": assigned_to,
        "notes": notes,
        "change_reason": change_reason,
    }
    try:
        update_data = PendencyUpdate(
            workflow_status=parse_status(workflow_status),
            action=action.strip(),
            action_date=parse_optional_date(action_date, "data da ação"),
            new_due_date=parse_optional_date(new_due_date, "novo vencimento"),
            deadline=parse_optional_date(deadline, "data limite"),
            assigned_to=assigned_to.strip(),
            notes=notes.strip(),
        )
        if update_data.workflow_status is WorkflowStatus.DESCARTADA and not change_reason.strip():
            raise HTTPException(
                status_code=400,
                detail="motivo obrigatório para descartar a pendência",
            )
    except HTTPException as exc:
        detail_data = store.get_pendency_detail(pendency_id, container.clock.today())
        if detail_data is None:
            raise HTTPException(status_code=404, detail="Pendência não encontrada") from exc
        response = _render_detail(
            request,
            templates,
            detail_data,
            form_error=f"Não foi possível salvar: {exc.detail}.",
            form_values=form_values,
        )
        response.status_code = 400
        return response
    service = container.pendency_service(store)
    service.update(
        pendency_id,
        update_data,
        note=change_reason.strip(),
        actor=container.settings.operator_name,
    )
    return RedirectResponse(url=f"/pendencies/{pendency_id}?saved=1", status_code=303)


@router.post("/pendencies/{pendency_id}/status", response_class=HTMLResponse)
def update_status(
    pendency_id: int,
    request: Request,
    workflow_status: str = Form(...),
    undo: bool = Form(False),
    change_reason: str = Form(""),
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    new_status = parse_status(workflow_status)
    if not undo and new_status is WorkflowStatus.DESCARTADA and not change_reason.strip():
        raise HTTPException(
            status_code=400,
            detail="motivo obrigatório para descartar a pendência",
        )
    previous = store.get_pendency_detail(pendency_id, container.clock.today())
    if previous is None:
        raise NotFoundError("pendência não encontrada")
    previous_status = previous.view.workflow_status
    view = container.pendency_service(store).update_status(
        pendency_id,
        new_status,
        note="" if undo else change_reason.strip(),
        actor=container.settings.operator_name,
    )
    toast = None
    if not undo and view.workflow_status != previous_status:
        toast = {
            "message": f"Status alterado para {view.workflow_status.label}.",
            "previous_status": previous_status.value,
            "pendency_id": pendency_id,
        }
    response = templates.TemplateResponse(
        request=request,
        name="partials/row.html",
        context={
            "request": request,
            "p": view,
            "statuses": list(WorkflowStatus),
            "closing_statuses": [status.value for status in CLOSED_STATUSES],
            "toast": toast,
            "clear_toast": bool(undo),
        },
    )
    response.headers["HX-Trigger-After-Swap"] = "status-changed"
    return response
