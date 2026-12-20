from __future__ import annotations

import os
from collections.abc import Iterable, Mapping

SAFE_ENV_KEYS = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TZ",
        "TMPDIR",
        "DISPLAY",
        "XAUTHORITY",
        "WAYLAND_DISPLAY",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "VIRTUAL_ENV",
        "PLAYWRIGHT_BROWSERS_PATH",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
        "NODE_EXTRA_CA_CERTS",
    }
)
BRADESCO_CREDENTIAL_KEYS = ("BRADESCO_LOGIN", "BRADESCO_LOGIN_USER", "BRADESCO_LOGIN_PASSWORD")
ALLIANZ_CREDENTIAL_KEYS = ("ALLIANZ_LOGIN", "ALLIANZ_LOGIN_PASSWORD")


def build_subprocess_env(
    *,
    credential_keys: Iterable[str] = (),
    extra: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Monta ambiente mínimo para workers, sem herdar segredos não usados."""
    env = {key: value for key, value in os.environ.items() if key in SAFE_ENV_KEYS}
    for key in credential_keys:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    if extra:
        env.update({key: str(value) for key, value in extra.items()})
    return env
