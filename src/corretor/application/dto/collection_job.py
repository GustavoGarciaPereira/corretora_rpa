from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from corretor.domain.enums import CollectionJobStatus, RunStatus

from .collection_outcome import CollectionOutcome


@dataclass(frozen=True, slots=True)
class CollectionJob:
    id: str
    status: CollectionJobStatus
    include_discovery: bool
    total: int = 0
    completed: int = 0
    current_slug: str = ""
    current_name: str = ""
    outcomes: tuple[CollectionOutcome, ...] = ()
    error: str = ""
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @property
    def running(self) -> bool:
        return self.status in {
            CollectionJobStatus.QUEUED,
            CollectionJobStatus.RUNNING,
        }

    @property
    def terminal(self) -> bool:
        return self.status.is_terminal

    @property
    def progress_percent(self) -> int:
        if self.total <= 0:
            return 0
        return min(100, round(self.completed * 100 / self.total))

    @property
    def summary(self) -> str:
        if self.status is CollectionJobStatus.QUEUED:
            return "Aguardando na fila…"
        if self.running:
            return "Atualizando dados…"
        if self.status is CollectionJobStatus.SUCCESS:
            return "Atualização concluída."
        if self.status is CollectionJobStatus.PARTIAL:
            return "Atualização concluída com pendências."
        if self.status is CollectionJobStatus.NEEDS_ATTENTION:
            return "A atualização precisa de reconexão."
        if self.status is CollectionJobStatus.FAILED:
            return "Não foi possível atualizar os dados."
        return self.status.label

    @property
    def has_failures(self) -> bool:
        return any(
            outcome.status
            in {
                RunStatus.FAILED,
                RunStatus.PARTIAL,
                RunStatus.NEEDS_ATTENTION,
            }
            for outcome in self.outcomes
        )


__all__ = ["CollectionJob"]
