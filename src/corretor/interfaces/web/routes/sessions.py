from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..access import require_local_access
from ..dependencies import get_container, get_store, get_templates

router = APIRouter(dependencies=[Depends(require_local_access)])

RENEW_BRADESCO = (
    "uv run python tools/discover_portal.py --slug bradesco "
    "--state data/sessions/bradesco.json --pause"
)
RENEW_ALLIANZ = (
    "uv run python tools/discover_portal.py --slug allianz "
    '--url "https://www.allianznet.com.br/ngx-azb-epac/public/home" --channel chrome'
)
MANUAL_COMMANDS = {
    "bradesco": RENEW_BRADESCO,
    "allianz": RENEW_ALLIANZ,
}
MANUAL_HINTS = {
    "bradesco": (
        "Faça o login manual, navegue até AUTO/Propostas Pendentes e clique em "
        "Resume no Playwright Inspector. Depois copie o novo state.json para o "
        "caminho acima."
    ),
    "allianz": (
        "Faça o login no navegador. O sistema tenta abrir a tela legada "
        "automaticamente; se não conseguir, abra Gestão → Financeiro → Gestão "
        "de Parcelas. Depois pressione ENTER no terminal e copie o state.json "
        "gerado para o caminho acima."
    ),
}


def _state(item) -> tuple[str, str]:
    return item.state.label, item.state.css_class


def _portal_name(container: Container, slug: str) -> str:
    for manifest in container.plugins.manifests():
        if manifest.slug == slug:
            return manifest.name
    return slug.title()


def _manager(container: Container, slug: str):
    manager = container.renewals.get(slug)
    if manager is None:
        raise HTTPException(status_code=404, detail="Renovação não configurada")
    return manager


def _state_path(container: Container, slug: str):
    if slug == "bradesco":
        return container.settings.bradesco_state_path
    if slug == "allianz":
        return container.settings.allianz_state_path
    return None


@router.get("/sessions", response_class=HTMLResponse)
def sessions(
    request: Request,
    expired: bool = False,
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    health = store.list_insurer_health(container.stale_before())
    rows = []
    for item in health:
        manager = container.renewals.get(item.slug)
        state_path = _state_path(container, item.slug)
        state_exists = bool(state_path and state_path.exists())
        label, badge = _state(item)
        if manager is not None and not state_exists:
            label, badge = "expirada", "danger"
        rows.append(
            {
                "health": item,
                "label": label,
                "badge": badge,
                "manager": manager,
                "renewal": manager.status() if manager is not None else None,
                "auto_available": manager.auto_available() if manager is not None else False,
                "state_exists": state_exists,
                "state_path": state_path,
                "manual_command": MANUAL_COMMANDS.get(item.slug, ""),
                "manual_hint": MANUAL_HINTS.get(item.slug, ""),
            }
        )

    return templates.TemplateResponse(
        request=request,
        name="sessions.html",
        context={
            "request": request,
            "rows": rows,
            "expired": expired,
            "renewal_enabled": container.settings.session_renewal_enabled,
        },
    )


def _renewal_response(
    request: Request,
    templates: Jinja2Templates,
    container: Container,
    slug: str,
):
    manager = _manager(container, slug)
    return templates.TemplateResponse(
        request=request,
        name="partials/renewal_status.html",
        context={
            "request": request,
            "slug": slug,
            "renewal": manager.status(),
            "renewal_enabled": container.settings.session_renewal_enabled,
            "auto_available": manager.auto_available(),
            "needs_renewal": True,
        },
    )


@router.post("/sessions/{slug}/renew", response_class=HTMLResponse)
def renew_session(
    slug: str,
    request: Request,
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    _manager(container, slug).start()
    return _renewal_response(request, templates, container, slug)


@router.post("/sessions/{slug}/auto-login", response_class=HTMLResponse)
def auto_login_session(
    slug: str,
    request: Request,
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    _manager(container, slug).start(auto=True)
    return _renewal_response(request, templates, container, slug)


@router.post("/sessions/{slug}/expire")
def expire_session(
    slug: str,
    container: Container = Depends(get_container),
):
    _manager(container, slug).force_expire()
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
    mode: str = "dashboard",
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    manager = _manager(container, slug)
    return templates.TemplateResponse(
        request=request,
        name="partials/renewal_watch_status.html",
        context={
            "request": request,
            "slug": slug,
            "name": _portal_name(container, slug),
            "renewal": manager.status(),
            "mode": "plugins" if mode == "plugins" else "dashboard",
        },
    )
