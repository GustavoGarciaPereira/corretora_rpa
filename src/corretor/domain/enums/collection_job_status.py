from __future__ import annotations

from enum import StrEnum


class CollectionJobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    NEEDS_ATTENTION = "AGUARDANDO_INTERVENCAO"

    @property
    def label(self) -> str:
        return {
            CollectionJobStatus.QUEUED: "Aguardando",
            CollectionJobStatus.RUNNING: "Atualizando",
            CollectionJobStatus.SUCCESS: "Atualização concluída",
            CollectionJobStatus.PARTIAL: "Atualização parcial",
            CollectionJobStatus.FAILED: "Não foi possível atualizar",
            CollectionJobStatus.NEEDS_ATTENTION: "Reconexão pendente",
        }[self]

    @property
    def css_class(self) -> str:
        return {
            CollectionJobStatus.QUEUED: "muted",
            CollectionJobStatus.RUNNING: "running",
            CollectionJobStatus.SUCCESS: "success",
            CollectionJobStatus.PARTIAL: "partial",
            CollectionJobStatus.FAILED: "failed",
            CollectionJobStatus.NEEDS_ATTENTION: "attention",
        }[self]

    @property
    def is_terminal(self) -> bool:
        return self not in {CollectionJobStatus.QUEUED, CollectionJobStatus.RUNNING}


__all__ = ["CollectionJobStatus"]
