from __future__ import annotations

from corretor.infrastructure.config import Settings
from corretor.infrastructure.scheduling import daily_collection_trigger


def test_gatilho_diario_roda_de_segunda_a_sexta() -> None:
    settings = Settings(
        scheduler_days="mon-fri",
        scheduler_hour=8,
        scheduler_minute=30,
    )

    trigger = daily_collection_trigger(settings)
    fields = [str(field) for field in trigger.fields]

    assert fields[4] == "mon-fri"
    assert fields[5] == "8"
    assert fields[6] == "30"
