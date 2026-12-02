from __future__ import annotations


def test_run_daily_job_coleta_marca_vencidas_e_expurga(container, monkeypatch) -> None:
    calls: list[str] = []

    monkeypatch.setattr(container, "collect_all", lambda: calls.append("collect") or [])
    monkeypatch.setattr(container, "mark_overdue", lambda: calls.append("overdue") or 2)
    monkeypatch.setattr(container, "purge_evidence", lambda: calls.append("purge") or 1)

    container.run_daily_job()

    assert calls == ["collect", "overdue", "purge"]
