from __future__ import annotations

from datetime import timedelta
from math import ceil
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from corretor.application.dto import RunFilters
from corretor.domain.enums import RunStatus
from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..dependencies import get_container, get_store, get_templates

router = APIRouter()

PAGE_SIZE = 20
PERIOD_OPTIONS = (
    ("1", "Últimas 24h"),
    ("7", "Últimos 7 dias"),
    ("30", "Últimos 30 dias"),
    ("90", "Últimos 90 dias"),
)
VALID_RUN_STATUSES = {status.value for status in RunStatus}


def _runs_url(insurer: str, status: str, period: str, page: int) -> str:
    params = {
        key: value
        for key, value in {"insurer": insurer, "status": status, "period": period}.items()
        if value
    }
    if page > 1:
        params["page"] = str(page)
    query = urlencode(params)
    return f"/runs?{query}" if query else "/runs"


@router.get("/runs", response_class=HTMLResponse)
def runs(
    request: Request,
    insurer: str = "",
    status: str = "",
    period: str = "",
    page: str = "1",
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    insurer = insurer.strip()
    status = status.strip().upper()
    if status not in VALID_RUN_STATUSES:
        status = ""
    valid_periods = {key for key, _label in PERIOD_OPTIONS}
    period = period.strip()
    if period not in valid_periods:
        period = ""
    started_after = container.clock.now() - timedelta(days=int(period)) if period else None
    filters = RunFilters(insurer_slug=insurer, status=status, started_after=started_after)
    total = store.count_runs(filters)
    total_pages = max(1, ceil(total / PAGE_SIZE)) if total else 1
    try:
        page_number = int(str(page).strip())
    except ValueError:
        page_number = 1
    page = max(1, min(page_number, total_pages))
    offset = (page - 1) * PAGE_SIZE
    run_rows = store.list_runs(PAGE_SIZE, offset=offset, filters=filters)
    is_partial = request.headers.get("HX-Request") == "true"
    context = {
        "request": request,
        "runs": run_rows,
        "insurers": store.list_insurers(),
        "statuses": list(RunStatus),
        "periods": PERIOD_OPTIONS,
        "selected_insurer": insurer,
        "selected_status": status,
        "selected_period": period,
        "is_filtered": bool(insurer or status or period),
        "total": total,
        "page": page,
        "total_pages": total_pages,
        "start_index": 0 if total == 0 else offset + 1,
        "end_index": min(total, offset + len(run_rows)),
        "has_prev": page > 1,
        "has_next": page < total_pages,
        "prev_url": _runs_url(insurer, status, period, page - 1),
        "next_url": _runs_url(insurer, status, period, page + 1),
        "partial": is_partial,
    }
    name = "partials/runs_content.html" if is_partial else "runs.html"
    return templates.TemplateResponse(request=request, name=name, context=context)
