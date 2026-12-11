from __future__ import annotations

from corretor.domain.enums import RunStatus


def test_reinicio_marca_execucao_em_andamento_como_falha(container) -> None:
    with container.session() as store:
        insurer = store.create_insurer("demo", "Seguradora Demo", "demo")
        assert insurer.id is not None
        run = store.start_run(insurer.id, container.clock.now())
        assert run.id is not None

    container.initialize()

    with container.session() as store:
        health = store.list_insurer_health(container.stale_before())
        item = next(item for item in health if item.slug == "demo")
        assert item.last_status is RunStatus.FAILED
        assert "reinício" in item.last_error
