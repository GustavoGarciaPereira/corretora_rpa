from __future__ import annotations

from typing import Protocol, runtime_checkable

from corretor.domain.entities import AdapterFetchResult, AdapterManifest, RawInstallment


class InsurerAdapter(Protocol):
    manifest: AdapterManifest

    def fetch_pending(self) -> list[RawInstallment]:
        """Retorna um snapshot completo das parcelas pendentes.

        Deve levantar AdapterError (ou subclasse) em falha/parse parcial.
        """
        ...


@runtime_checkable
class ReportedInsurerAdapter(Protocol):
    """Adapter que consegue relatar fontes concluídas e fontes com erro."""

    def fetch_pending(self) -> list[RawInstallment]: ...

    def fetch_pending_report(self) -> AdapterFetchResult: ...
