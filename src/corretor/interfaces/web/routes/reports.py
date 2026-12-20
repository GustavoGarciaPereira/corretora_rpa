from __future__ import annotations

import csv
import io
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates

from corretor.application.dto import ACTION_FILTER, PendencyFilters, PendencyView
from corretor.application.logic import (
    SEM_PRODUTOR,
    SEM_PRODUTOR_LABEL,
    aging_bucket_label,
    build_management_report,
)
from corretor.domain.enums import PendencyKind
from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..csv_safety import neutralize_csv_row
from ..dependencies import get_container, get_store, get_templates

router = APIRouter()

CSV_HEADERS = [
    "Seguradora",
    "Tipo",
    "Segurado",
    "Apólice",
    "Ramo",
    "Parcela",
    "Vencimento",
    "Dias de atraso",
    "Faixa de atraso",
    "Valor (R$)",
    "Status",
    "Produtor",
    "Ação",
]


def _filter_items(
    items: list[PendencyView],
    *,
    insurer: str,
    producer: str,
    kind: str,
) -> list[PendencyView]:
    selected_kind: str | None = None
    if kind:
        try:
            selected_kind = PendencyKind(kind).value
        except ValueError:
            return []
    filtered: list[PendencyView] = []
    for item in items:
        if insurer and item.insurer_slug != insurer:
            continue
        if producer:
            if producer == SEM_PRODUTOR:
                if item.producer.strip():
                    continue
            elif item.producer.strip() != producer:
                continue
        if selected_kind and item.kind.value != selected_kind:
            continue
        filtered.append(item)
    return filtered


def _report_query(insurer: str, producer: str, kind: str) -> str:
    query = urlencode(
        {
            key: value
            for key, value in {"insurer": insurer, "producer": producer, "kind": kind}.items()
            if value
        }
    )
    return f"?{query}" if query else ""


def _producer_options(items: list[PendencyView]) -> list[dict[str, str]]:
    values = sorted(
        {item.producer.strip() for item in items if item.producer.strip()},
        key=str.casefold,
    )
    options = [{"value": value, "label": value} for value in values]
    if any(not item.producer.strip() for item in items):
        options.append({"value": SEM_PRODUTOR, "label": SEM_PRODUTOR_LABEL})
    return options


def _load_filtered(
    store: SqlAlchemyStore,
    container: Container,
    insurer: str,
    producer: str,
    kind: str,
) -> tuple[list[PendencyView], list[PendencyView], str, str, str]:
    today = container.clock.today()
    all_items = store.list_pendencies(PendencyFilters(status=ACTION_FILTER), today)
    insurer = insurer.strip()
    producer = producer.strip()
    kind = kind.strip().upper()
    items = _filter_items(all_items, insurer=insurer, producer=producer, kind=kind)
    return all_items, items, insurer, producer, kind


@router.get("/relatorios", response_class=HTMLResponse)
def reports(
    request: Request,
    insurer: str = "",
    producer: str = "",
    kind: str = "",
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    all_items, items, insurer, producer, kind = _load_filtered(
        store, container, insurer, producer, kind
    )
    today = container.clock.today()
    report = build_management_report(items, today)
    is_partial = request.headers.get("HX-Request") == "true"
    export_url = "/export-relatorio.csv" + _report_query(insurer, producer, kind)
    context = {
        "request": request,
        "report": report,
        "insurers": store.list_insurers(),
        "producer_options": _producer_options(all_items),
        "kinds": list(PendencyKind),
        "selected_insurer": insurer,
        "selected_producer": producer,
        "selected_kind": kind,
        "is_filtered": bool(insurer or producer or kind),
        "export_report_url": export_url,
        "partial": is_partial,
    }
    name = "partials/report_content.html" if is_partial else "relatorios.html"
    return templates.TemplateResponse(request=request, name=name, context=context)


@router.get("/export-relatorio.csv")
def export_report(
    insurer: str = "",
    producer: str = "",
    kind: str = "",
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
):
    _all_items, items, _insurer, _producer, _kind = _load_filtered(
        store, container, insurer, producer, kind
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(CSV_HEADERS)
    for item in items:
        writer.writerow(
            neutralize_csv_row(
                [
                    item.insurer_name,
                    item.kind.label,
                    item.insured_name,
                    item.policy_number,
                    item.branch,
                    item.installment_number,
                    item.due_date.strftime("%d/%m/%Y"),
                    item.days_overdue if item.is_overdue else 0,
                    aging_bucket_label(item),
                    f"{item.amount_cents / 100:.2f}".replace(".", ",") if item.amount_cents else "",
                    item.workflow_status.label,
                    item.producer,
                    item.action,
                ]
            )
        )
    content = "\ufeff" + buffer.getvalue()
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="relatorio-parcelas-'
                f'{container.clock.today().isoformat()}.csv"'
            )
        },
    )
