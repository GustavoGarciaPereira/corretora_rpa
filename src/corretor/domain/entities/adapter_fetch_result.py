from __future__ import annotations

from dataclasses import dataclass

from corretor.domain.entities.raw_installment import RawInstallment
from corretor.domain.enums import PendencyKind


@dataclass(frozen=True, slots=True)
class AdapterFetchResult:
    """Snapshot de uma coleta, com os tipos que concluíram e erros por fonte.

    Um adapter que não consegue ler nenhuma fonte deve levantar AdapterError em
    vez de retornar este resultado. Quando há erros, a coleta é PARTIAL e o diff
    só pode regularizar pendências dos tipos concluídos.
    """

    items: tuple[RawInstallment, ...]
    completed_kinds: frozenset[PendencyKind]
    errors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))
        object.__setattr__(self, "completed_kinds", frozenset(self.completed_kinds))
        object.__setattr__(self, "errors", tuple(self.errors))
        if not self.completed_kinds:
            raise ValueError("completed_kinds não pode ser vazio")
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
