from __future__ import annotations

from .domain_error import DomainError


class AdapterError(DomainError):
    """Falha ao coletar dados de uma seguradora."""

    def __init__(self, message: str, *, evidence: dict[str, object] | None = None) -> None:
        super().__init__(message)
        # Detalhes que só podem ir para a evidência local, nunca para a UI.
        self.evidence = evidence or {}
