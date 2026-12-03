from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from corretor.domain.enums import RunStatus
from corretor.domain.errors import NotFoundError
from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..dependencies import get_container, get_store, get_templates

router = APIRouter()


def _plugins_context(
    request: Request,
    store: SqlAlchemyStore,
    container: Container,
) -> dict:
    health = store.list_insurer_health(container.stale_before())
    manifests = container.plugins.manifests()
    manifest_slugs = {manifest.slug for manifest in manifests}
    orphan_insurers = [item for item in health if item.slug not in manifest_slugs]
    return {
        "request": request,
        "manifests": manifests,
        "plugin_errors": container.plugins.errors,
        "health_by_slug": {item.slug: item for item in health},
        "orphan_insurers": orphan_insurers,
        "bradesco_state_exists": container.settings.bradesco_state_path.exists(),
        "bradesco_state_path": container.settings.bradesco_state_path,
    }


@router.get("/plugins", response_class=HTMLResponse)
def plugins(
    request: Request,
    message: str = "",
    message_kind: str = "success",
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    context = _plugins_context(request, store, container)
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
    container: Container = Depends(get_container),
):
    try:
        outcome = container.collect(slug, auto_renew=True, wait_for_renewal=True)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if outcome.ok:
        message_kind = "success"
    elif outcome.status is RunStatus.FAILED:
        message_kind = "error"
    else:
        message_kind = "warning"
    message = f"{outcome.insurer_name}: {outcome.status.label}"
    if outcome.status is RunStatus.NEEDS_ATTENTION:
        message += ". Renove a conexão em Conexões."
    query = urlencode({"message": message, "message_kind": message_kind})
    return RedirectResponse(url=f"/plugins?{query}", status_code=303)
