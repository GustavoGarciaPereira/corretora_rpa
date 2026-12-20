from __future__ import annotations

import subprocess  # noqa: F401 - reexportado para monkeypatch em testes

from .config import Settings
from .credentials import credentials_available_allianz
from .renewal import SessionRenewalManager, terminate_worker


class AllianzRenewalManager(SessionRenewalManager):
    """Compatibilidade: perfil da Allianz vem do manifest declarativo."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings, slug="allianz")

    def _has_credentials(self) -> bool:
        if self.profile.credential_provider == "allianz":
            return credentials_available_allianz(self.settings)
        return super()._has_credentials()

    def _terminate_worker(
        self,
        pid: int,
        *,
        markers: tuple[str, ...] = (),
        trusted: bool = False,
    ) -> bool:
        return terminate_worker(pid, markers=markers, trusted=trusted)


__all__ = ["AllianzRenewalManager"]
