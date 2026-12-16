from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from corretor.infrastructure import renewal as renewal_module
from corretor.infrastructure.config import Settings
from corretor.infrastructure.renewal import SessionRenewalManager


def settings(tmp_path) -> Settings:
    return Settings(
        bradesco_state_path=tmp_path / "bradesco.json",
        session_renewal_enabled=True,
        bradesco_auto_login_enabled=True,
        bradesco_credential_source="env",
        bradesco_login_user="",
        bradesco_login_password=None,
    )


class FakeProcess:
    def __init__(self, pid: int) -> None:
        self.pid = pid

    def poll(self) -> None:
        return None


def _fake_popen(spawned: list[FakeProcess]):
    def start(*args, **kwargs):
        process = FakeProcess(pid=10_000 + len(spawned))
        spawned.append(process)
        return process

    return start


def _write_result(
    manager: SessionRenewalManager,
    status: str,
    *,
    finished_at: datetime | None = None,
) -> None:
    manager.result_path.parent.mkdir(parents=True, exist_ok=True)
    manager.result_path.write_text(
        json.dumps(
            {
                "status": status,
                "message": "tentativa anterior",
                "started_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
                "finished_at": (finished_at or datetime.now(UTC)).isoformat(),
            }
        ),
        encoding="utf-8",
    )


def test_login_automatico_sem_credenciais_nao_abre_navegador(tmp_path) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    status = manager.start(auto=True)
    assert status.status == "credentials"
    assert "credenciais" in status.message


def test_resultado_de_renovacao_e_privado_e_redige_url(tmp_path) -> None:
    manager = SessionRenewalManager(settings(tmp_path))

    status = manager._write("error", "falha em https://portal.example/x?token=SEGREDO")

    assert "SEGREDO" not in status.message
    assert "SEGREDO" not in manager.result_path.read_text(encoding="utf-8")
    assert "redacted" in manager.result_path.read_text(encoding="utf-8").lower()
    mode = manager.result_path.stat().st_mode & 0o777
    assert mode == 0o600


def test_leitura_de_resultado_antigo_redige_url(tmp_path) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    manager.result_path.write_text(
        json.dumps(
            {
                "status": "error",
                "message": "falha https://portal.example/y?session=ANTIGO",
                "started_at": datetime.now(UTC).isoformat(),
                "finished_at": datetime.now(UTC).isoformat(),
            }
        ),
        encoding="utf-8",
    )

    status = manager.status()

    assert status is not None
    assert "ANTIGO" not in status.message
    assert "redacted" in status.message.lower()


def test_resultado_running_orfao_vira_erro(tmp_path) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    result = tmp_path / "bradesco-renewal.json"
    result.write_text(
        json.dumps(
            {
                "status": "running",
                "message": "antigo",
                "started_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
                "finished_at": datetime.now(UTC).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    status = manager.status()
    assert status.status == "error"
    assert "expirou" in status.message


def test_forcar_expiracao_remove_sessao_e_resultado(tmp_path) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    manager.settings.bradesco_state_path.write_text("{}", encoding="utf-8")
    manager.result_path.write_text("{}", encoding="utf-8")

    assert manager.force_expire() is True
    assert not manager.settings.bradesco_state_path.exists()
    assert not manager.result_path.exists()
    assert manager.force_expire() is False


def test_start_nao_abre_dois_workers(tmp_path, monkeypatch) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    spawned: list[FakeProcess] = []
    monkeypatch.setattr(renewal_module.subprocess, "Popen", _fake_popen(spawned))
    monkeypatch.setattr(renewal_module, "credentials_available", lambda settings: True)

    first = manager.start(auto=True)
    second = manager.start(auto=True)

    assert first.status == "running"
    assert second.status == "running"
    assert len(spawned) == 1


def test_resultado_de_sucesso_remove_screenshot_anterior(tmp_path) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    screenshot = manager.result_path.with_suffix(".png")
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    screenshot.write_bytes(b"conteudo-sensivel")
    _write_result(manager, "success")

    status = manager.status()

    assert status.status == "success"
    assert not screenshot.exists()


def test_inicio_de_renovacao_remove_screenshot_anterior(tmp_path, monkeypatch) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    screenshot = manager.result_path.with_suffix(".png")
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    screenshot.write_bytes(b"conteudo-sensivel")
    spawned: list[FakeProcess] = []
    monkeypatch.setattr(renewal_module.subprocess, "Popen", _fake_popen(spawned))
    monkeypatch.setattr(renewal_module, "credentials_available", lambda settings: True)

    status = manager.start(auto=True)

    assert status.status == "running"
    assert not screenshot.exists()


def test_cooldown_evita_nova_tentativa_apos_falha(tmp_path, monkeypatch) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    _write_result(manager, "error")
    spawned: list[FakeProcess] = []
    monkeypatch.setattr(renewal_module.subprocess, "Popen", _fake_popen(spawned))
    monkeypatch.setattr(renewal_module, "credentials_available", lambda settings: True)

    status = manager.start(auto=True, respect_cooldown=True)

    assert status.status == "error"
    assert "tentativa anterior" in status.message
    assert spawned == []


def test_start_manual_ignora_cooldown(tmp_path, monkeypatch) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    _write_result(manager, "error")
    spawned: list[FakeProcess] = []
    monkeypatch.setattr(renewal_module.subprocess, "Popen", _fake_popen(spawned))
    monkeypatch.setattr(renewal_module, "credentials_available", lambda settings: True)

    status = manager.start(auto=True)

    assert status.status == "running"
    assert len(spawned) == 1


def test_cooldown_expira(tmp_path, monkeypatch) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    _write_result(
        manager,
        "error",
        finished_at=datetime.now(UTC)
        - timedelta(seconds=manager.settings.bradesco_auto_login_cooldown_s + 1),
    )
    spawned: list[FakeProcess] = []
    monkeypatch.setattr(renewal_module.subprocess, "Popen", _fake_popen(spawned))
    monkeypatch.setattr(renewal_module, "credentials_available", lambda settings: True)

    status = manager.start(auto=True, respect_cooldown=True)

    assert status.status == "running"
    assert len(spawned) == 1


def test_renovacao_expirada_mata_worker_e_vira_erro(tmp_path) -> None:
    import subprocess
    import sys
    import time

    manager = SessionRenewalManager(settings(tmp_path))
    script = tmp_path / "renew_bradesco.py"
    script.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, str(script)],
        start_new_session=True,
    )
    try:
        started = datetime.now(UTC) - timedelta(seconds=manager._max_runtime_s() + 5)
        manager.result_path.parent.mkdir(parents=True, exist_ok=True)
        manager.result_path.write_text(
            json.dumps(
                {
                    "status": "running",
                    "message": "antiga",
                    "started_at": started.isoformat(),
                    "finished_at": started.isoformat(),
                    "pid": process.pid,
                }
            ),
            encoding="utf-8",
        )

        status = manager.status()

        assert status.status == "error"
        assert "expirou" in status.message
        deadline = time.monotonic() + 3
        while process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert process.poll() is not None
        assert manager._read() is not None
        assert manager._read().status == "error"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_wait_timeout_encerra_worker_e_permite_nova_tentativa(tmp_path, monkeypatch) -> None:
    manager = SessionRenewalManager(settings(tmp_path))
    spawned: list[FakeProcess] = []
    killed: list[tuple] = []
    monkeypatch.setattr(renewal_module.subprocess, "Popen", _fake_popen(spawned))
    monkeypatch.setattr(renewal_module, "credentials_available", lambda settings: True)
    monkeypatch.setattr(
        renewal_module,
        "terminate_worker",
        lambda pid, **kwargs: killed.append((pid, kwargs)) or True,
    )

    first = manager.start(auto=True)
    assert first.status == "running"

    timed_out = manager.wait(timeout=0)

    assert timed_out.status == "error"
    assert "tempo esgotado" in timed_out.message
    assert killed and killed[0][0] == spawned[0].pid
    assert killed[0][1]["trusted"] is True
    assert manager.status().status == "error"

    second = manager.start(auto=True)
    assert second.status == "running"
    assert len(spawned) == 2
