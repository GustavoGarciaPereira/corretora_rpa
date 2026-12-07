from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

from corretor.infrastructure.evidence.retention import purge_capture_dirs


def touch_with_age(path, days: int) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "page.html").write_text("<html></html>", encoding="utf-8")
    timestamp = (datetime.now(UTC) - timedelta(days=days)).timestamp()
    os.utime(path, (timestamp, timestamp))


def test_retencao_remove_capturas_antigas(tmp_path) -> None:
    old = tmp_path / "bradesco" / "20260101T000000Z"
    recent = tmp_path / "bradesco" / "20261201T000000Z"
    touch_with_age(old, 31)
    touch_with_age(recent, 1)

    removed = purge_capture_dirs(tmp_path, 30)

    assert removed == 1
    assert not old.exists()
    assert recent.exists()


def test_retencao_zero_desativa_expurgo(tmp_path) -> None:
    old = tmp_path / "bradesco" / "20260101T000000Z"
    touch_with_age(old, 365)

    assert purge_capture_dirs(tmp_path, 0) == 0
    assert old.exists()


def test_retencao_sem_diretorio_retorna_zero(tmp_path) -> None:
    assert purge_capture_dirs(tmp_path / "ausente", 30) == 0
