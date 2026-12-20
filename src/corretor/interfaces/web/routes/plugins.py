from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from corretor.domain.enums import RunOrigin, RunStatus
from corretor.domain.errors import CollectionInProgressError, NotFoundError
from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..access import require_local_for_auto_renew
from ..dependencies import get_container, get_store, get_templates
from .common import active_renewal_watch, visible_job

router = APIRouter()


def _plugins_context(
    request: Request,
    store: SqlAlchemyStore,
    container: Container,
    job_id: str = "",
) -> dict:
    health = store.list_insurer_health(container.stale_before())
    all_manifests = container.plugins.manifests()
    manifest_slugs = {manifest.slug for manifest in all_manifests}
    orphan_insurers = [item for item in health if item.slug not in manifest_slugs]
    manifests = [
        manifest
        for manifest in all_manifests
        if container.settings.environment == "development" or manifest.slug != "demo"
    ]
    session_by_slug: dict[str, dict] = {}
    for manifest in all_manifests:
        if manifest.session is None or not manifest.requires_session:
            continue
        state_path = container.session_state_path(manifest.slug)
        if state_path is not None:
            session_by_slug[manifest.slug] = {
                "path": state_path,
                "exists": state_path.exists(),
            }
    job = container.jobs.get(job_id) if job_id else visible_job(container)
    return {
        "request": request,
        "manifests": manifests,
        "plugin_errors": container.plugins.errors,
        "health_by_slug": {item.slug: item for item in health},
        "orphan_insurers": orphan_insurers,
        "renewal_watch": active_renewal_watch(container, health),
        "session_by_slug": session_by_slug,
        "job": job,
        "collection_mode": "plugins",
        "auto_collection": container.auto_collection_status(),
    }


@router.get("/plugins", response_class=HTMLResponse)
def plugins(
    request: Request,
    message: str = "",
    message_kind: str = "success",
    job_id: str = "",
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    context = _plugins_context(request, store, container, job_id=job_id)
    allowed_kinds = {"success", "warning", "error"}
    context.update(
        {
            "message": message[:300],
            "message_kind": message_kind if message_kind in allowed_kinds else "warning",
        }
    )
    return templates.TemplateResponse(
        request=request,
        name="plugins.html",
        context=context,
    )


@router.post("/plugins/{slug}/collect")
def collect_plugin(
    slug: str,
    request: Request,
    auto_renew: bool = True,
    container: Container = Depends(get_container),
):
    require_local_for_auto_renew(request, container, auto_renew)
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
        query = urlencode({"job_id": job.id})
        return RedirectResponse(url=f"/plugins?{query}", status_code=303)

    try:
        outcome = container.collect(
            slug, auto_renew=auto_renew, wait_for_renewal=False, origin=RunOrigin.WEB.value
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CollectionInProgressError:
        query = urlencode(
            {
                "message": f"Já existe uma coleta em andamento para {slug}. Aguarde.",
                "message_kind": "warning",
            }
        )
        return RedirectResponse(url=f"/plugins?{query}", status_code=303)

    if outcome.renewal_started:
        message_kind = "warning"
        message = f"{outcome.insurer_name}: conexão expirada. Reconectando em segundo plano…"
    elif outcome.ok:
        message_kind = "success"
        message = f"{outcome.insurer_name}: {outcome.status.label}"
    elif outcome.status is RunStatus.FAILED:
        message_kind = "error"
        message = f"{outcome.insurer_name}: {outcome.status.label}"
    else:
        message_kind = "warning"
        message = f"{outcome.insurer_name}: {outcome.status.label}"
        if outcome.status is RunStatus.NEEDS_ATTENTION:
            message += ". Reconecte em Conexões."
    query = urlencode({"message": message, "message_kind": message_kind})
    return RedirectResponse(url=f"/plugins?{query}", status_code=303)
