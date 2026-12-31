from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from corretor.application.logic.auth import (
    create_session_token,
    verify_operator_credentials,
)
from corretor.infrastructure.container import Container

from ..auth import SESSION_COOKIE, client_key, sanitize_next_path
from ..dependencies import get_container, get_templates
from ..login_rate_limit import LoginRateLimiter

logger = logging.getLogger(__name__)

router = APIRouter()


def _login_page(
    templates: Jinja2Templates,
    request: Request,
    *,
    error: str = "",
    username: str = "",
    next_path: str = "/",
    status_code: int = 200,
    headers: dict[str, str] | None = None,
):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "request": request,
            "error": error,
            "username": username,
            "next_path": next_path,
        },
        status_code=status_code,
        headers=headers,
    )


@router.get("/login", response_class=HTMLResponse)
def login_form(
    request: Request,
    next_path: str = Query("", alias="next"),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    if not container.settings.auth_enabled:
        return RedirectResponse("/", status_code=303)
    target = sanitize_next_path(next_path)
    if getattr(request.state, "authenticated", False):
        return RedirectResponse(target, status_code=303)
    return _login_page(templates, request, next_path=target)


@router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    next_path: str = Form("", alias="next"),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    settings = container.settings
    if not settings.auth_enabled:
        return RedirectResponse("/", status_code=303)
    target = sanitize_next_path(next_path)
    limiter: LoginRateLimiter = request.app.state.login_limiter
    key = client_key(request)
    retry_after = limiter.retry_after(key)
    if retry_after > 0:
        return _login_page(
            templates,
            request,
            error=f"Muitas tentativas de login. Tente novamente em {retry_after} s.",
            username=username.strip()[:64],
            next_path=target,
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )
    credentials = request.app.state.operator_credentials
    if credentials is None:
        return _login_page(
            templates,
            request,
            error="Login indisponível no momento.",
            username="",
            next_path=target,
            status_code=503,
        )
    if not verify_operator_credentials(
        username,
        password,
        credentials.username,
        credentials.password_hash,
    ):
        limiter.record_failure(key)
        logger.warning(
            "login do operador falhou (usuário=%r, cliente=%s)",
            username.strip()[:64],
            key,
        )
        return _login_page(
            templates,
            request,
            error="Usuário ou senha inválidos.",
            username=username.strip()[:64],
            next_path=target,
            status_code=401,
        )
    limiter.reset(key)
    ttl_seconds = settings.auth_session_ttl_minutes * 60
    token = create_session_token(
        credentials.username,
        credentials.password_hash,
        credentials.session_secret,
        ttl_seconds=ttl_seconds,
    )
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )
    logger.info("login do operador realizado (usuário=%s)", credentials.username)
    return response


@router.post("/logout")
def logout(
    request: Request,
    container: Container = Depends(get_container),
):
    settings = container.settings
    target = "/login" if settings.auth_enabled else "/"
    response = RedirectResponse(target, status_code=303)
    if settings.auth_enabled:
        response.delete_cookie(
            SESSION_COOKIE,
            path="/",
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
        )
        logger.info("logout do operador realizado")
    return response
