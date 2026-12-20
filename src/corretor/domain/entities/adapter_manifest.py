from __future__ import annotations

import re
from dataclasses import dataclass, field

from .session_config import SessionConfig


@dataclass(frozen=True, slots=True)
class AdapterManifest:
    slug: str
    name: str
    version: str
    description: str = ""
    mode: str = "python"
    status: str = "ready"
    capabilities: tuple[str, ...] = ("read_only",)
    requires_session: bool = False
    session: SessionConfig | None = None
    config: dict[str, object] = field(default_factory=dict)
    secret_config: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9-]*", self.slug):
            raise ValueError(f"slug inválido: {self.slug!r}")
        if not self.name.strip():
            raise ValueError("name é obrigatório")
        if not self.version.strip():
            raise ValueError("version é obrigatória")
        if self.mode not in {"python", "recipe"}:
            raise ValueError(f"mode inválido: {self.mode!r}")
        if self.status not in {"ready", "discovery", "disabled"}:
            raise ValueError(f"status inválido: {self.status!r}")
        if not isinstance(self.capabilities, tuple):
            object.__setattr__(self, "capabilities", tuple(self.capabilities))
        if "read_only" not in self.capabilities:
            raise ValueError("todo adapter deve declarar a capability 'read_only'")
        if not isinstance(self.config, dict):
            raise ValueError("config deve ser um mapa")
        object.__setattr__(self, "config", dict(self.config))
        if not isinstance(self.secret_config, tuple):
            object.__setattr__(self, "secret_config", tuple(self.secret_config or ()))
        if isinstance(self.session, dict):
            session_data = dict(self.session)
            for key in ("worker_markers", "credential_env_keys"):
                if key in session_data and not isinstance(session_data[key], tuple):
                    session_data[key] = tuple(session_data[key] or ())
            object.__setattr__(self, "session", SessionConfig(**session_data))
        elif self.session is not None and not isinstance(self.session, SessionConfig):
            raise ValueError("session deve ser um mapa SessionConfig")
