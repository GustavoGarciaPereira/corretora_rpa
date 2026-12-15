from __future__ import annotations

from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request

from corretor.infrastructure.container import Container

from .dependencies import get_container

# ``testclient`` é o host sintético do Starlette TestClient; não existe como
# cliente de rede real e permite testar o painel local sem abrir exceções na
# aplicação em produção.
LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1", "testclient"})
LOCAL_ONLY_DETAIL = "Conexões só podem ser gerenciadas a partir da máquina local"
HOST_NOT_ALLOWED_DETAIL = "Host não permitido"


def _hostname(value: str) -> str | None:
    candidate = value.strip().lower()
    if not candidate:
        return None
    if any(ch.isspace() for ch in candidate):
        return None
    if any(ch in candidate for ch in ("/", "?", "#", "@", "\\")):
        return None
    try:
        parsed = urlsplit(f"//{candidate}")
        _ = parsed.port
    except ValueError:
        return None
    if parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        return None
    return parsed.hostname


def parse_allowed_hosts(raw: str) -> frozenset[str]:
    hosts: set[str] = set()
    for part in raw.split(","):
        hostname = _hostname(part)
        if hostname:
            hosts.add(hostname)
    return frozenset(hosts)


def is_allowed_host(host_header: str, allowed_hosts: str) -> bool:
    """Valida o header Host contra a allowlist (proteção contra DNS rebinding)."""
    hostname = _hostname(host_header)
    if hostname is None:
        return False
    return hostname in parse_allowed_hosts(allowed_hosts)


def is_local_request(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in LOCAL_HOSTS


def require_local_access(
    request: Request,
    container: Annotated[Container, Depends(get_container)],
) -> None:
    if not container.settings.session_renewal_local_only:
        return
    if not is_local_request(request):
        raise HTTPException(status_code=403, detail=LOCAL_ONLY_DETAIL)


def require_local_for_auto_renew(
    request: Request,
    container: Container,
    auto_renew: bool,
) -> None:
    """Aplica o gate de loopback sempre que a coleta pode abrir o navegador."""
    if not auto_renew:
        return
    if not container.settings.session_renewal_local_only:
        return
    if not is_local_request(request):
        raise HTTPException(status_code=403, detail=LOCAL_ONLY_DETAIL)


def origin_is_same_site(origin: str, host_header: str, request_scheme: str) -> bool:
    """Compara Origin com o Host da request, normalizando portas padrão."""
    if not origin or origin == "null":
        return False
    try:
        parsed_origin = urlsplit(origin)
        parsed_host = urlsplit(f"//{host_header}")
    except ValueError:
        return False
    if parsed_origin.scheme not in {"http", "https"}:
        return False
    if not parsed_origin.hostname or not parsed_host.hostname:
        return False
    if parsed_origin.hostname.lower() != parsed_host.hostname.lower():
        return False
    default_port = 443 if request_scheme == "https" else 80
    try:
        origin_port = parsed_origin.port or (443 if parsed_origin.scheme == "https" else 80)
        host_port = parsed_host.port or default_port
    except ValueError:
        return False
    return origin_port == host_port


__all__ = [
    "HOST_NOT_ALLOWED_DETAIL",
    "LOCAL_HOSTS",
    "LOCAL_ONLY_DETAIL",
    "is_allowed_host",
    "is_local_request",
    "origin_is_same_site",
    "parse_allowed_hosts",
    "require_local_access",
    "require_local_for_auto_renew",
]
