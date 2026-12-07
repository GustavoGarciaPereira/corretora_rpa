from __future__ import annotations

from .domain_error import DomainError


class CollectionInProgressError(DomainError):
    """Já existe uma coleta em andamento para a seguradora."""
