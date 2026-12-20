from __future__ import annotations

from datetime import UTC, date, datetime
from urllib.parse import urlencode

from fastapi import HTTPException, Request
from fastapi.templating import Jinja2Templates

from corretor.application.dto import (
    ACTION_FILTER,
    OPEN_FILTER,
    OVERDUE_FILTER,
    SEM_PRODUTOR,
    SEM_PRODUTOR_LABEL,
    CollectionJob,
    InsurerHealth,
    PendencyFilters,
)
from corretor.domain.enums import (
    CLOSED_STATUSES,
    InsurerState,
    PendencyKind,
    WorkflowStatus,
)
from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore


def filters_from_query(
    insurer: str, status: str, q: str, kind: str = "", producer: str = ""
) -> PendencyFilters:
    return PendencyFilters(
        insurer_slug=insurer.strip(),
        status=status.strip(),
        q=q.strip(),
        kind=kind.strip(),
        producer=producer.strip(),
    )


def filter_query(filters: PendencyFilters) -> str:
    return urlencode(
        {
            "insurer": filters.insurer_slug,
            "kind": filters.kind,
            "status": filters.status,
            "q": filters.q,
            "producer": filters.producer,
        }
    )


def _producer_options(producers: list[str]) -> list[dict[str, str]]:
    options = [{"value": value, "label": value} for value in producers if value]
    if any(not value for value in producers):
        options.append({"value": SEM_PRODUTOR, "label": SEM_PRODUTOR_LABEL})
    return options


def parse_status(value: str) -> WorkflowStatus:
    try:
        return WorkflowStatus(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Status inválido") from exc


def parse_optional_date(value: str, field: str = "data") -> date | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{field} inválida") from exc


def attention_detail(item: InsurerHealth) -> str:
    return {
        InsurerState.FAILED: (
            "Não foi possível atualizar os dados. Tente novamente; se persistir, "
            "veja os detalhes em Coletas."
        ),
        InsurerState.PARTIAL: (
            "A atualização foi concluída em parte. Confira os detalhes antes de usar os números."
        ),
        InsurerState.NEEDS_ATTENTION: (
            "A conexão precisa ser renovada para voltar a atualizar os dados."
        ),
        InsurerState.STALE: (
            "Os dados estão desatualizados. Atualize para ver as pendências mais recentes."
        ),
        InsurerState.NEVER_COLLECTED: "Ainda não houve uma atualização concluída.",
    }[item.state]


def _error_items(health: list[InsurerHealth]) -> list[dict]:
    items: list[dict] = []
    for item in health:
        state = item.state
        if not state.needs_attention:
            continue
        if state is InsurerState.NEEDS_ATTENTION:
            retry_label = "Tentar novamente"
        elif state is InsurerState.STALE:
            retry_label = "Atualizar agora"
        elif state is InsurerState.NEVER_COLLECTED:
            retry_label = "Coletar agora"
        else:
            retry_label = "Tentar novamente"
        items.append(
            {
                "slug": item.slug,
                "name": item.name,
                "state": state,
                "detail": attention_detail(item),
                "error": item.last_error,
                "when": item.last_run_at,
                "last_success_at": item.last_success_at,
                "retry_label": retry_label,
                "needs_session": state is InsurerState.NEEDS_ATTENTION,
            }
        )
    return items


def _attention_breakdown(health: list[InsurerHealth]) -> dict[str, int]:
    failed_states = {
        InsurerState.FAILED,
        InsurerState.PARTIAL,
        InsurerState.NEEDS_ATTENTION,
    }
    return {
        "failed": sum(1 for item in health if item.state in failed_states),
        "stale": sum(1 for item in health if item.state is InsurerState.STALE),
        "never": sum(1 for item in health if item.state is InsurerState.NEVER_COLLECTED),
    }


def _is_filtered(filters: PendencyFilters) -> bool:
    return bool(
        filters.insurer_slug
        or filters.q
        or filters.kind
        or filters.producer
        or filters.status not in ("", OPEN_FILTER)
    )


def active_renewal_watch(container: Container, health: list[InsurerHealth]) -> list[dict]:
    running = [
        slug for slug, manager in container.renewals.items() if manager.status().status == "running"
    ]
    if not running:
        return []
    names = {item.slug: item.name for item in health}
    for manifest in container.plugins.manifests():
        if manifest.slug in running:
            names.setdefault(manifest.slug, manifest.name)
    return [{"slug": slug, "name": names[slug]} for slug in sorted(running) if slug in names]


def visible_job(container: Container) -> CollectionJob | None:
    """Job em andamento ou recém-concluído, para manter o status na tela."""
    running = container.jobs.running()
    if running is not None:
        return running
    latest = container.jobs.latest()
    if latest is None or not latest.terminal or latest.finished_at is None:
        return None
    age = datetime.now(UTC).replace(tzinfo=None) - latest.finished_at
    if age.total_seconds() > 120:
        return None
    return latest


def dashboard_context(
    request: Request,
    store: SqlAlchemyStore,
    container: Container,
    filters: PendencyFilters,
    message: str = "",
    message_kind: str = "success",
    job: CollectionJob | None = None,
) -> dict:
    today = container.clock.today()
    health = store.list_insurer_health(container.stale_before())
    scoped_health = [
        item for item in health if not filters.insurer_slug or item.slug == filters.insurer_slug
    ]
    scoped_attention = [item for item in scoped_health if item.state.needs_attention]
    query = filter_query(filters)
    scope_filters = PendencyFilters(
        insurer_slug=filters.insurer_slug,
        kind=filters.kind,
        q=filters.q,
        producer=filters.producer,
    )
    overdue_action_count = store.count_by_status(scope_filters, WorkflowStatus.VENCIDA)
    action_query = urlencode(
        {
            "insurer": filters.insurer_slug,
            "kind": filters.kind,
            "status": ACTION_FILTER,
            "q": filters.q,
            "producer": filters.producer,
        }
    )
    overdue_cta_url = f"/?{action_query}"
    return {
        "request": request,
        "pendencies": store.list_pendencies(filters, today),
        "summary": store.summary(today, container.stale_before(), filters),
        "insurers": store.list_insurers(),
        "producer_options": _producer_options(store.list_producers()),
        "health": health,
        "health_by_slug": {item.slug: item for item in health},
        "attention_insurers": len(scoped_attention),
        "attention_breakdown": _attention_breakdown(scoped_health),
        "runs": store.list_runs(6),
        "filters": filters,
        "filters_query": query,
        "is_filtered": _is_filtered(filters),
        "export_csv_url": f"/export.csv?{query}",
        "export_planilha_url": f"/export-planilha.csv?{query}",
        "closing_statuses": [status.value for status in CLOSED_STATUSES],
        "statuses": list(WorkflowStatus),
        "kinds": list(PendencyKind),
        "today": today,
        "message": message,
        "message_kind": message_kind,
        "error_items": _error_items(health),
        "renewal_watch": active_renewal_watch(container, health),
        "job": job or visible_job(container),
        "auto_collection": container.auto_collection_status(),
        "overdue_action_count": overdue_action_count,
        "show_overdue_cta": (
            filters.status in {OPEN_FILTER, OVERDUE_FILTER} and overdue_action_count > 0
        ),
        "overdue_cta_url": overdue_cta_url,
    }


def render_dashboard(
    templates: Jinja2Templates,
    request: Request,
    store: SqlAlchemyStore,
    container: Container,
    filters: PendencyFilters,
    *,
    partial: bool,
    message: str = "",
    message_kind: str = "success",
    job: CollectionJob | None = None,
    renewal_watch: list[dict] | None = None,
):
    context = dashboard_context(
        request,
        store,
        container,
        filters,
        message=message,
        message_kind=message_kind,
        job=job,
    )
    context["renewal_watch"] = renewal_watch or context.get("renewal_watch", [])
    context["partial"] = partial
    name = "partials/dashboard_content.html" if partial else "dashboard.html"
    return templates.TemplateResponse(request=request, name=name, context=context)
