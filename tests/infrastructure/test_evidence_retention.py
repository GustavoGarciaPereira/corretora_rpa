from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from corretor.infrastructure.evidence import FileEvidenceStore


def touch_with_age(path: Path, days: int) -> None:
    path.write_text("{}", encoding="utf-8")
    timestamp = (datetime.now(UTC) - timedelta(days=days)).timestamp()
    os.utime(path, (timestamp, timestamp))


def test_purge_remove_antigos_e_preserva_recentes(tmp_path) -> None:
    store = FileEvidenceStore(tmp_path)
    old = tmp_path / "000001-demo.json"
    recent = tmp_path / "000002-demo.json"
    touch_with_age(old, 91)
    touch_with_age(recent, 1)

    removed = store.purge_older_than(datetime.now(UTC) - timedelta(days=90))

    assert removed == 1
    assert not old.exists()
    assert recent.exists()


def test_purge_sem_diretorio_retorna_zero(tmp_path) -> None:
    store = FileEvidenceStore(tmp_path / "ausente")

    assert store.purge_older_than(datetime.now(UTC)) == 0


def test_container_expurga_com_a_retencao_configurada(container, settings) -> None:
    old = settings.evidence_dir / "000001-demo.json"
    recent = settings.evidence_dir / "000002-demo.json"
    touch_with_age(old, 91)
    touch_with_age(recent, 1)

    removed = container.purge_evidence()

    assert removed == 1
    assert not old.exists()
    assert recent.exists()


def test_container_expurga_screenshots_de_sessao(container, settings) -> None:
    sessions_dir = settings.bradesco_state_path.parent
    old_screenshot = sessions_dir / "login-antigo.png"
    recent_screenshot = sessions_dir / "login-recente.png"
    touch_with_age(old_screenshot, 91)
    touch_with_age(recent_screenshot, 1)

    removed = container.purge_evidence()

    assert removed == 1
    assert not old_screenshot.exists()
    assert recent_screenshot.exists()
