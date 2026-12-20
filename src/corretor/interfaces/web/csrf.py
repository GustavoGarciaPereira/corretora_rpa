from __future__ import annotations

import secrets

from fastapi import HTTPException, Request

CSRF_COOKIE = "corretor_csrf"
CSRF_HEADER = "X-CSRF-Token"
CSRF_FIELD = "csrf_token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def valid_csrf_token(token: str | None) -> bool:
    return bool(token) and 20 <= len(token) <= 128


async def require_csrf(request: Request) -> None:
    """Double-submit CSRF: cookie da sessão local comparada com header/campo."""
    if request.method.upper() in SAFE_METHODS:
        return
    expected = getattr(request.state, "csrf_token", "") or request.cookies.get(CSRF_COOKIE, "")
    supplied = request.headers.get(CSRF_HEADER, "").strip()
    if not supplied:
        try:
            form = await request.form()
        except Exception as exc:  # noqa: BLE001 - formulário inválido/ausente
            raise HTTPException(status_code=403, detail="Token CSRF ausente") from exc
        raw = form.get(CSRF_FIELD)
        supplied = raw.strip() if isinstance(raw, str) else ""
    if (
        not valid_csrf_token(expected)
        or not supplied
        or not secrets.compare_digest(expected, supplied)
    ):
        raise HTTPException(status_code=403, detail="Token CSRF inválido")
