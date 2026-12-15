from __future__ import annotations

import logging
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

from corretor.infrastructure.container import Container
from corretor.infrastructure.evidence import FileEvidenceStore


def touch_dir_with_age(path: Path, days: int) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "page.html").write_text("<html></html>", encoding="utf-8")
    timestamp = (datetime.now(UTC) - timedelta(days=days)).timestamp()
    os.utime(path, (timestamp, timestamp))


def touch_with_age(path: Path, days: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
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


def test_container_usa_retencao_curta_para_screenshots(container, settings) -> None:
    sessions_dir = settings.bradesco_state_path.parent
    expired = sessions_dir / "falha-antiga.png"
    recent = sessions_dir / "falha-recente.png"
    touch_with_age(expired, 8)
    touch_with_age(recent, 6)

    removed = container.purge_evidence()

    assert removed == 1
    assert not expired.exists()
    assert recent.exists()


def test_initialize_expurga_antigos_mesmo_com_scheduler_desligado(settings) -> None:
    old_evidence = settings.evidence_dir / "000001-demo.json"
    touch_with_age(old_evidence, 91)
    old_capture = settings.discovery_dir / "bradesco" / "20250101T000000Z"
    touch_dir_with_age(old_capture, 91)
    recent_capture = settings.discovery_dir / "bradesco" / "20261210T000000Z"
    touch_dir_with_age(recent_capture, 1)
    old_screenshot = settings.bradesco_state_path.parent / "antigo.png"
    touch_with_age(old_screenshot, 8)

    container = Container(settings)
    container.initialize()

    assert not old_evidence.exists()
    assert not old_capture.exists()
    assert recent_capture.exists()
    assert not old_screenshot.exists()


def test_coleta_dispara_expurgo(container, settings) -> None:
    old_evidence = settings.evidence_dir / "000099-demo.json"
    touch_with_age(old_evidence, 91)

    container.collect("demo", auto_renew=False)

    assert not old_evidence.exists()


def test_evidencias_banco_e_diretorios_sao_privados(settings) -> None:
    container = Container(settings)
    container.init_db()

    path = Path(container.evidence.save(1, "demo", {"ok": True}))

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(settings.evidence_dir.stat().st_mode) == 0o700
    db_path = Path(settings.database_url.removeprefix("sqlite:///"))
    assert stat.S_IMODE(db_path.stat().st_mode) == 0o600


def test_startup_avisa_quando_diretorio_sensivel_esta_aberto(settings, caplog) -> None:
    settings.discovery_dir.mkdir(parents=True, exist_ok=True)
    settings.discovery_dir.chmod(0o755)
    caplog.set_level(logging.WARNING)
    container = Container(settings)

    container.initialize()

    assert "permissões abertas" in caplog.text
