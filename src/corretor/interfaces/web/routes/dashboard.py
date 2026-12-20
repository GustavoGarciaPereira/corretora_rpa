from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from corretor.application.dto import OPEN_FILTER
from corretor.domain.enums import RunOrigin, RunStatus
from corretor.domain.errors import CollectionInProgressError, NotFoundError
from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..access import require_local_for_auto_renew
from ..dependencies import get_container, get_store, get_templates
from ..text import plural
from .common import filters_from_query, render_dashboard

router = APIRouter()


def _renewal_watch(outcomes) -> list[dict]:
    return [
        {"slug": outcome.insurer_slug, "name": outcome.insurer_name}
        for outcome in outcomes
        if outcome.renewal_started
    ]


@router.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    insurer: str = "",
    status: str | None = None,
    q: str = "",
    kind: str = "",
    producer: str = "",
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    filters = filters_from_query(
        insurer, status if status is not None else OPEN_FILTER, q, kind, producer
    )
    partial = request.headers.get("HX-Request") == "true"
    return render_dashboard(templates, request, store, container, filters, partial=partial)


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard_partial(
    request: Request,
    insurer: str = "",
    status: str | None = None,
    q: str = "",
    kind: str = "",
    producer: str = "",
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    filters = filters_from_query(
        insurer, status if status is not None else OPEN_FILTER, q, kind, producer
    )
    return render_dashboard(templates, request, store, container, filters, partial=True)


@router.post("/collect", response_class=HTMLResponse)
def collect_now(
    request: Request,
    auto_renew: bool = True,
    insurer: str = Form(""),
    status: str = Form(OPEN_FILTER),
    q: str = Form(""),
    kind: str = Form(""),
    producer: str = Form(""),
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    require_local_for_auto_renew(request, container, auto_renew)
    filters = filters_from_query(insurer, status, q, kind, producer)
    if container.settings.background_collection_enabled:
        job = container.jobs.submit_all(
            include_discovery=True, auto_renew=auto_renew, origin=RunOrigin.WEB.value
        )
        return render_dashboard(
            templates,
            request,
            store,
            container,
            filters,
            partial=True,
            job=job,
        )

    outcomes = container.collect_all(
        auto_renew=auto_renew, wait_for_renewal=False, origin=RunOrigin.WEB.value
    )
    successes = sum(1 for outcome in outcomes if outcome.ok)
    partials = [outcome for outcome in outcomes if outcome.partial]
    attention_outcomes = [
        outcome
        for outcome in outcomes
        if outcome.status is RunStatus.NEEDS_ATTENTION and not outcome.renewal_started
    ]
    failed_outcomes = [
        outcome
        for outcome in outcomes
        if outcome.status not in {RunStatus.SUCCESS, RunStatus.PARTIAL, RunStatus.NEEDS_ATTENTION}
    ]
    renewal_watch = _renewal_watch(outcomes)
    if renewal_watch:
        names = ", ".join(item["name"] for item in renewal_watch)
        if successes:
            message = (
                f"Coleta concluída em {plural(successes, 'seguradora', 'seguradoras')}. "
                f"Reconectando com {names} em segundo plano…"
            )
        else:
            message = f"Conexão expirada em {names}. Reconectando em segundo plano…"
        kind = "warning"
    elif attention_outcomes:
        names = ", ".join(outcome.insurer_name for outcome in attention_outcomes)
        if successes or partials:
            message = (
                f"Coleta concluída em {plural(successes, 'seguradora', 'seguradoras')}. "
                f"A conexão com {names} precisa ser renovada."
            )
        else:
            message = f"A conexão com {names} precisa ser renovada."
        kind = "warning"
    elif not outcomes:
        message = (
            "Nenhuma seguradora pronta para coletar. "
            "Seguradoras em homologação podem ser coletadas manualmente em Seguradoras."
        )
        kind = "warning"
    elif partials:
        details = [plural(successes, "sucesso", "sucessos")]
        if failed_outcomes:
            details.append(plural(len(failed_outcomes), "falha", "falhas"))
        details.append(plural(len(partials), "coleta parcial", "coletas parciais"))
        message = f"Coleta concluída: {', '.join(details)}. Detalhes abaixo."
        kind = "warning"
    elif failed_outcomes:
        message = (
            f"Coleta concluída: {plural(successes, 'sucesso', 'sucessos')}, "
            f"{plural(len(failed_outcomes), 'falha', 'falhas')}. Detalhes abaixo."
        )
        kind = "warning" if successes else "error"
    else:
        message = f"Coleta concluída em {plural(successes, 'seguradora', 'seguradoras')}."
        kind = "success"
    return render_dashboard(
        templates,
        request,
        store,
        container,
        filters,
        partial=True,
        message=message,
        message_kind=kind,
        renewal_watch=renewal_watch,
    )


@router.post("/collect/{slug}", response_class=HTMLResponse)
def collect_one(
    slug: str,
    request: Request,
    auto_renew: bool = True,
    insurer: str = Form(""),
    status: str = Form(OPEN_FILTER),
    q: str = Form(""),
    kind: str = Form(""),
    producer: str = Form(""),
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    require_local_for_auto_renew(request, container, auto_renew)
    filters = filters_from_query(insurer, status, q, kind, producer)
    if container.settings.background_collection_enabled:
        manifest = next(
            (item for item in container.plugins.manifests() if item.slug == slug),
            None,
        )
        if manifest is None:
            raise HTTPException(status_code=404, detail=f"plugin não encontrado: {slug}")
        job = container.jobs.submit_one(
            slug, name=manifest.name, auto_renew=auto_renew, origin=RunOrigin.WEB.value
        )
        return render_dashboard(
            templates,
            request,
            store,
            container,
            filters,
            partial=True,
            job=job,
        )

    try:
        outcome = container.collect(
            slug, auto_renew=auto_renew, wait_for_renewal=False, origin=RunOrigin.WEB.value
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CollectionInProgressError:
        return render_dashboard(
            templates,
            request,
            store,
            container,
            filters,
            partial=True,
            message=f"Já existe uma coleta em andamento para {slug}. Aguarde a conclusão.",
            message_kind="warning",
        )

    renewal_watch = _renewal_watch([outcome])
    if outcome.renewal_started:
        message = f"Conexão expirada em {outcome.insurer_name}. Reconectando em segundo plano…"
        kind = "warning"
    elif outcome.partial:
        message = f"Coleta parcial: {outcome.insurer_name}. Detalhes abaixo."
        kind = "warning"
    elif outcome.ok:
        message = f"Coleta concluída: {outcome.insurer_name}."
        kind = "success"
    elif outcome.status is RunStatus.NEEDS_ATTENTION:
        message = f"A conexão com {outcome.insurer_name} precisa ser renovada."
        kind = "warning"
    else:
        message = f"Falha ao coletar {outcome.insurer_name}. Detalhes abaixo."
        kind = "error"
    return render_dashboard(
        templates,
        request,
        store,
        container,
        filters,
        partial=True,
        message=message,
        message_kind=kind,
        renewal_watch=renewal_watch,
    )


@router.post("/mark-overdue", response_class=HTMLResponse)
def mark_overdue(
    request: Request,
    insurer: str = Form(""),
    status: str = Form(OPEN_FILTER),
    q: str = Form(""),
    kind: str = Form(""),
    producer: str = Form(""),
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    filters = filters_from_query(insurer, status, q, kind, producer)
    count = container.pendency_service(store).mark_overdue()
    message = (
        f"{plural(count, 'pendência marcada como vencida', 'pendências marcadas como vencidas')}."
        if count
        else "Nenhuma pendência nova para marcar como vencida."
    )
    return render_dashboard(
        templates,
        request,
        store,
        container,
        filters,
        partial=True,
        message=message,
        message_kind="success",
    )
