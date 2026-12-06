from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class FetchWindow:
    """Período efetivamente verificado por uma fonte.

    A ausência de uma parcela só pode ser tratada como regularização dentro
    deste intervalo. Fora dele, a fonte não verificou o dado.
    """

    start: date
    end: date

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise ValueError("janela com início posterior ao fim")

    def contains(self, value: date) -> bool:
        return self.start <= value <= self.end
