from __future__ import annotations

import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler as default_http_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from corretor.domain.errors import NotFoundError
from corretor.infrastructure.config import Settings
from corretor.infrastructure.container import Container
from corretor.infrastructure.logging import configure_logging as _configure_structured_logging
from corretor.infrastructure.logging import request_id_var
from corretor.infrastructure.operator_auth import (
    OperatorCredentials,
    resolve_operator_credentials,
)

from .access import (
    HOST_NOT_ALLOWED_DETAIL,
    LOCAL_ONLY_DETAIL,
    is_allowed_host,
    is_local_request,
    origin_is_same_site,
)
from .auth import is_public_path, session_from_request
from .csrf import CSRF_COOKIE, new_csrf_token, require_csrf, valid_csrf_token
from .filters import register_filters
from .login_rate_limit import LoginRateLimiter
from .routes import ROUTERS

logger = logging.getLogger(__name__)

_LOCAL_ONLY_HTML = """<!doctype html>
<html lang="pt-BR">
<head><meta charset="utf-8"><title>Acesso restrito</title></head>
<body>
  <main>
    <h1>Acesso restrito</h1>
    <p>O painel só pode ser acessado a partir da máquina local.</p>
    <p>Para acesso remoto, use VPN/SSH com autenticação. A autenticação da
    Etapa 2 é pré-requisito.</p>
  </main>
</body>
</html>"""

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self'; font-src 'self'; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
}


REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def configure_logging(level: str, log_format: str = "json") -> None:
    _configure_structured_logging(level, log_format)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level, settings.log_format)
    if settings.environment == "development":
        logger.warning(
            "ENVIRONMENT=development: /docs, /redoc e /openapi.json habilitados; "
            "use production fora do desenvolvimento"
        )
    if not settings.panel_local_only and not settings.auth_enabled:
        raise RuntimeError("PANEL_LOCAL_ONLY=false exige AUTH_ENABLED=true")
    operator_credentials: OperatorCredentials | None = None
    if settings.auth_enabled:
        operator_credentials = resolve_operator_credentials(settings)
    else:
        logger.warning(
            "AUTH_ENABLED=false: painel sem login; mantenha PANEL_LOCAL_ONLY=true ou use VPN/SSH"
        )
    container = Container(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        container.initialize()
        container.start_scheduler()
        try:
            yield
        finally:
            container.shutdown()

    docs_enabled = settings.environment.strip().lower() == "development"
    app = FastAPI(
        title=settings.app_name,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.container = container
    app.state.operator_credentials = operator_credentials
    app.state.login_limiter = LoginRateLimiter(
        settings.auth_login_max_attempts,
        settings.auth_login_lockout_seconds,
    )

    def _wants_html(request: Request) -> bool:
        return "text/html" in request.headers.get("accept", "").lower()

    def _not_found_response(request: Request, detail: str):
        if not _wants_html(request):
            return JSONResponse({"detail": detail}, status_code=404)
        templates = getattr(request.app.state, "templates", None)
        message = detail if detail and detail not in {"Not Found"} else "Página não encontrada"
        if templates is None:
            return HTMLResponse(
                f"<!doctype html><html lang='pt-BR'><body><h1>{message}</h1>"
                "<p><a href='/'>Voltar ao painel</a></p></body></html>",
                status_code=404,
            )
        return templates.TemplateResponse(
            request=request,
            name="404.html",
            context={"request": request, "detail": message},
            status_code=404,
        )

    @app.exception_handler(NotFoundError)
    async def not_found_handler(request: Request, exc: NotFoundError):
        return _not_found_response(request, str(exc))

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 404 and _wants_html(request):
            detail = exc.detail if isinstance(exc.detail, str) else "Página não encontrada"
            return _not_found_response(request, detail)
        return await default_http_exception_handler(request, exc)

    @app.middleware("http")
    async def reject_cross_origin_state_change(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin", "")
            if origin and not origin_is_same_site(
                origin,
                request.headers.get("host", request.url.netloc),
                request.url.scheme,
            ):
                return JSONResponse(
                    {"detail": "Origem não permitida para alteração de estado"},
                    status_code=403,
                )
        return await call_next(request)

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        request.state.auth_enabled = settings.auth_enabled
        authenticated = not settings.auth_enabled
        request.state.authenticated = authenticated
        request.state.operator_username = ""
        if settings.auth_enabled and operator_credentials is not None:
            session = session_from_request(request, operator_credentials)
            if session is not None:
                authenticated = True
                request.state.authenticated = True
                request.state.operator_username = session.username
        if authenticated or is_public_path(request.url.path):
            return await call_next(request)
        if request.headers.get("HX-Request", "").lower() == "true":
            return Response(status_code=200, headers={"HX-Redirect": "/login"})
        if request.method in {"GET", "HEAD"} and request.url.path not in {"/", ""}:
            next_target = request.url.path
            if request.url.query:
                next_target = f"{next_target}?{request.url.query}"
            location = f"/login?next={quote(next_target, safe='/')}"
            return RedirectResponse(location, status_code=303)
        return RedirectResponse("/login", status_code=303)

    @app.middleware("http")
    async def log_request_duration(request: Request, call_next):
        incoming = request.headers.get(REQUEST_ID_HEADER, "").strip()
        request_id = incoming if _REQUEST_ID_RE.fullmatch(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        try:
            try:
                response = await call_next(request)
            except Exception:
                logger.exception("erro não tratado em %s %s", request.method, request.url.path)
                raise
            response.headers.setdefault(REQUEST_ID_HEADER, request_id)
            if not request.url.path.startswith("/static/"):
                duration_ms = round((time.perf_counter() - started) * 1000, 1)
                logger.info(
                    "%s %s -> %s em %.0f ms",
                    request.method,
                    request.url.path,
                    response.status_code,
                    duration_ms,
                    extra={
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.url.path,
                        "status": response.status_code,
                        "duration_ms": duration_ms,
                    },
                )
            return response
        finally:
            request_id_var.reset(token)

    @app.middleware("http")
    async def local_only_panel(request: Request, call_next):
        if (
            not settings.panel_local_only
            or request.url.path in {"/health", "/healthz"}
            or is_local_request(request)
        ):
            return await call_next(request)
        if "text/html" in request.headers.get("accept", "").lower():
            return HTMLResponse(_LOCAL_ONLY_HTML, status_code=403)
        return JSONResponse({"detail": LOCAL_ONLY_DETAIL}, status_code=403)

    @app.middleware("http")
    async def reject_untrusted_host(request: Request, call_next):
        host_header = request.headers.get("host", "")
        if not is_allowed_host(host_header, settings.panel_allowed_hosts):
            return JSONResponse({"detail": HOST_NOT_ALLOWED_DETAIL}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def csrf_cookie(request: Request, call_next):
        existing = request.cookies.get(CSRF_COOKIE)
        token = existing if valid_csrf_token(existing) else new_csrf_token()
        request.state.csrf_token = token
        response = await call_next(request)
        if existing != token:
            response.set_cookie(
                CSRF_COOKIE,
                token,
                httponly=True,
                samesite="strict",
                secure=request.url.scheme == "https",
                path="/",
            )
        return response

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if request.url.scheme == "https":
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        content_type = response.headers.get("content-type", "").lower()
        if content_type.startswith("text/html") or "csv" in content_type or "excel" in content_type:
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    base_dir = Path(__file__).resolve().parent
    static_dir = base_dir / "static"
    app.mount(
        "/static",
        StaticFiles(directory=static_dir),
        name="static",
    )

    templates = Jinja2Templates(directory=base_dir / "templates")
    register_filters(templates.env)
    templates.env.globals["app_name"] = settings.app_name
    try:
        asset_version = str(int((static_dir / "style.css").stat().st_mtime))
    except OSError:
        asset_version = "1"
    templates.env.globals["asset_version"] = asset_version
    app.state.templates = templates

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> RedirectResponse:
        return RedirectResponse(url="/static/favicon.svg", status_code=308)

    for router in ROUTERS:
        app.include_router(router, dependencies=[Depends(require_csrf)])

    return app
