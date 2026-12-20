from __future__ import annotations

from enum import StrEnum


class RunOrigin(StrEnum):
    CLI = "cli"
    WEB = "web"
    SCHEDULER = "scheduler"
    SYSTEM = "system"

    @property
    def label(self) -> str:
        return {
            RunOrigin.CLI: "Manual (CLI)",
            RunOrigin.WEB: "Painel",
            RunOrigin.SCHEDULER: "Agendador",
            RunOrigin.SYSTEM: "Sistema",
        }[self]
