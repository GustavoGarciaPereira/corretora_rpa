from __future__ import annotations

from urllib.parse import unquote, urlsplit

from fastapi import Request

from corretor.application.logic.auth import OperatorSession, verify_session_token
from corretor.infrastructure.operator_auth import OperatorCredentials

SESSION_COOKIE = "corretor_session"
PUBLIC_PATHS = frozenset({"/login", "/health", "/healthz", "/favicon.ico"})


def is_public_path(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith("/static/")


def sanitize_next_path(raw: str | None) -> str:
    if not raw:
        return "/"
    value = raw.strip()
    if not value.startswith("/") or value.startswith("//"):
        return "/"
    if any(ch in value for ch in ("\\", "\r", "\n")):
        return "/"
    decoded = unquote(value)
    if decoded.startswith("//") or "://" in decoded:
        return "/"
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc:
        return "/"
    if parsed.path in {"/login", "/logout"}:
        return "/"
    return value


def session_from_request(
    request: Request,
    credentials: OperatorCredentials,
) -> OperatorSession | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    return verify_session_token(
        token,
        credentials.session_secret,
        credentials.password_hash,
        credentials.username,
    )


def client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


__all__ = [
    "PUBLIC_PATHS",
    "SESSION_COOKIE",
    "client_key",
    "is_public_path",
    "sanitize_next_path",
    "session_from_request",
]
