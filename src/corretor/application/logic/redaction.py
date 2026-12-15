from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

REDACTED = "<redacted>"
SENSITIVE_QUERY_KEYS = (
    "token",
    "session",
    "auth",
    "code",
    "password",
    "senha",
    "key",
    "secret",
    "jwt",
    "signature",
    "sig",
    "ticket",
    "assertion",
    "credential",
    "state",
)

_URL_PATTERN = re.compile(r"https?://[^\s<>'\"\)\]\}]+")
_TRAILING_PUNCTUATION = ".,;:"


def redact_url(url: str) -> str:
    """Mascara valores sensíveis de query string e senha embutida na URL."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return url
    netloc = parsed.netloc
    if parsed.password is not None:
        host = parsed.hostname or ""
        if parsed.port is not None:
            host = f"{host}:{parsed.port}"
        netloc = f"{parsed.username or ''}:{REDACTED}@{host}"
    if not parsed.query:
        return urlunsplit(parsed._replace(netloc=netloc))
    pairs: list[tuple[str, str]] = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if any(sensitive in key.lower() for sensitive in SENSITIVE_QUERY_KEYS):
            value = REDACTED
        pairs.append((key, value))
    return urlunsplit(parsed._replace(netloc=netloc, query=urlencode(pairs)))


def redact_urls(text: str | None) -> str:
    """Aplica ``redact_url`` a todas as URLs http(s) encontradas em um texto."""
    if not text:
        return text or ""

    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        trailing = ""
        while raw and raw[-1] in _TRAILING_PUNCTUATION:
            trailing = raw[-1] + trailing
            raw = raw[:-1]
        return redact_url(raw) + trailing

    return _URL_PATTERN.sub(_replace, text)


__all__ = ["REDACTED", "SENSITIVE_QUERY_KEYS", "redact_url", "redact_urls"]
