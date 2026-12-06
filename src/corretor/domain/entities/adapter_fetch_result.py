from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from corretor.domain.entities.fetch_window import FetchWindow
from corretor.domain.entities.raw_installment import RawInstallment
from corretor.domain.enums import PendencyKind


@dataclass(frozen=True, slots=True)
class AdapterFetchResult:
    """Snapshot de uma coleta, com os tipos que concluíram e erros por fonte.

    Um adapter que não consegue ler nenhuma fonte deve levantar AdapterError em
    vez de retornar este resultado. Quando há erros, a coleta é PARTIAL e o diff
    só pode regularizar pendências dos tipos concluídos.

    ``completed_windows`` restringe a regularização por ausência ao período que
    a fonte realmente verificou. Exemplo: a Consulta Expressa do Bradesco cobre
    90 dias; uma parcela vencida há 120 dias não pode ser regularizada só
    porque não apareceu nesse recorte.
    """

    items: tuple[RawInstallment, ...]
    completed_kinds: frozenset[PendencyKind]
    errors: tuple[str, ...] = ()
    completed_windows: Mapping[PendencyKind, FetchWindow] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))
        object.__setattr__(self, "completed_kinds", frozenset(self.completed_kinds))
        object.__setattr__(self, "errors", tuple(self.errors))
        if not self.completed_kinds:
            raise ValueError("completed_kinds não pode ser vazio")

        windows = dict(self.completed_windows)
        for kind, window in windows.items():
            if not isinstance(kind, PendencyKind):
                raise ValueError(f"tipo de janela inválido: {kind!r}")
            if not isinstance(window, FetchWindow):
                raise ValueError(f"janela inválida para {kind.value}")
            if kind not in self.completed_kinds:
                raise ValueError(f"janela para tipo não concluído: {kind.value}")
        object.__setattr__(self, "completed_windows", MappingProxyType(windows))

        item_kinds = {PendencyKind(item.kind) for item in self.items}
        unexpected = item_kinds - self.completed_kinds
        if unexpected:
            raise ValueError(
                "itens de tipos não concluídos: "
                + ", ".join(sorted(kind.value for kind in unexpected))
            )

    @property
    def is_partial(self) -> bool:
        return bool(self.errors)

    def window_for(self, kind: PendencyKind) -> FetchWindow | None:
        return self.completed_windows.get(kind)
