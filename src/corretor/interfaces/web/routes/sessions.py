from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..dependencies import get_container, get_store, get_templates

LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})


def require_local_access(
    request: Request,
    container: Container = Depends(get_container),
) -> None:
    if not container.settings.session_renewal_local_only:
        return
    host = request.client.host if request.client else ""
    if host not in LOCAL_HOSTS:
        raise HTTPException(
            status_code=403,
            detail="Conexões só podem ser gerenciadas a partir da máquina local",
        )


router = APIRouter(dependencies=[Depends(require_local_access)])

RENEW_BRADESCO = (
    "uv run python tools/discover_portal.py --slug bradesco "
    "--state data/sessions/bradesco.json --pause"
)


def _state(item) -> tuple[str, str]:
    return item.state.label, item.state.css_class


def _portal_name(container: Container, slug: str) -> str:
    for manifest in container.plugins.manifests():
        if manifest.slug == slug:
            return manifest.name
    return slug.title()


@router.get("/sessions", response_class=HTMLResponse)
def sessions(
    request: Request,
    expired: bool = False,
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    health = store.list_insurer_health(container.stale_before())
    state_exists = container.settings.bradesco_state_path.exists()
    rows = []
    for item in health:
        label, badge = _state(item)
        if item.slug == "bradesco" and not state_exists:
            label, badge = "expirada", "danger"
        rows.append({"health": item, "label": label, "badge": badge})

    return templates.TemplateResponse(
        request=request,
        name="sessions.html",
        context={
            "request": request,
            "rows": rows,
            "expired": expired,
            "bradesco_state_exists": state_exists,
            "bradesco_state_path": container.settings.bradesco_state_path,
            "renew_bradesco": RENEW_BRADESCO,
            "renewal": container.renewal.status(),
            "renewal_enabled": container.settings.session_renewal_enabled,
            "auto_available": container.renewal.auto_available(),
        },
    )


def _renewal_response(
    request: Request,
    templates: Jinja2Templates,
    container: Container,
    slug: str,
):
    if slug != "bradesco":
        raise HTTPException(status_code=404, detail="Renovação não configurada")
    return templates.TemplateResponse(
        request=request,
        name="partials/renewal_status.html",
        context={
            "request": request,
            "slug": slug,
            "renewal": container.renewal.status(),
            "renewal_enabled": container.settings.session_renewal_enabled,
            "auto_available": container.renewal.auto_available(),
        },
    )


@router.post("/sessions/{slug}/renew", response_class=HTMLResponse)
def renew_session(
    slug: str,
    request: Request,
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    if slug != "bradesco":
        raise HTTPException(status_code=404, detail="Renovação não configurada")
    container.renewal.start()
    return _renewal_response(request, templates, container, slug)


@router.post("/sessions/{slug}/auto-login", response_class=HTMLResponse)
def auto_login_session(
    slug: str,
    request: Request,
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    if slug != "bradesco":
        raise HTTPException(status_code=404, detail="Login automático não configurado")
    container.renewal.start(auto=True)
    return _renewal_response(request, templates, container, slug)


@router.post("/sessions/{slug}/expire")
def expire_session(
    slug: str,
    container: Container = Depends(get_container),
):
    if slug != "bradesco":
        raise HTTPException(status_code=404, detail="Sessão não configurada")
    container.renewal.force_expire()
    return RedirectResponse(url="/sessions?expired=1", status_code=303)


@router.get("/sessions/{slug}/renew/status", response_class=HTMLResponse)
def renewal_status(
    slug: str,
    request: Request,
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    return _renewal_response(request, templates, container, slug)


@router.get("/renewal/{slug}/status", response_class=HTMLResponse)
def renewal_watch_status(
    slug: str,
    request: Request,
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    if slug != "bradesco":
        raise HTTPException(status_code=404, detail="Renovação não configurada")
    return templates.TemplateResponse(
        request=request,
        name="partials/renewal_watch_status.html",
        context={
            "request": request,
            "slug": slug,
            "name": _portal_name(container, slug),
            "renewal": container.renewal.status(),
        },
    )
