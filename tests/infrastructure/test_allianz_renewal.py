from __future__ import annotations

from pydantic import SecretStr

from corretor.infrastructure import allianz_renewal as allianz_module
from corretor.infrastructure.allianz_renewal import AllianzRenewalManager
from corretor.infrastructure.config import Settings


class FakeProcess:
    def __init__(self, pid: int) -> None:
        self.pid = pid

    def poll(self) -> None:
        return None


def settings(tmp_path) -> Settings:
    return Settings(
        allianz_state_path=tmp_path / "allianz.json",
        session_renewal_enabled=True,
        allianz_auto_login_enabled=True,
        allianz_credential_source="env",
        allianz_login="corretor.teste",
        allianz_login_password=SecretStr("segredo"),
    )


def test_auto_available_com_credenciais(tmp_path) -> None:
    manager = AllianzRenewalManager(settings(tmp_path))
    assert manager.auto_available() is True


def test_auto_sem_credenciais_nao_inicia(tmp_path) -> None:
    settings_obj = Settings(
        allianz_state_path=tmp_path / "allianz.json",
        session_renewal_enabled=True,
        allianz_auto_login_enabled=True,
        allianz_credential_source="env",
        allianz_login="",
        allianz_login_password=None,
    )
    manager = AllianzRenewalManager(settings_obj)
    status = manager.start(auto=True)
    assert status.status == "credentials"
    assert "credenciais" in status.message


def test_start_auto_abre_worker(tmp_path, monkeypatch) -> None:
    manager = AllianzRenewalManager(settings(tmp_path))
    spawned: list[FakeProcess] = []

    def fake_popen(*args, **kwargs):
        process = FakeProcess(pid=20_000 + len(spawned))
        spawned.append(process)
        return process

    monkeypatch.setattr(allianz_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(allianz_module, "credentials_available_allianz", lambda settings: True)

    first = manager.start(auto=True)
    second = manager.start(auto=True)

    assert first.status == "running"
    assert second.status == "running"
    assert len(spawned) == 1


def test_start_manual_orienta_menu_da_spa(tmp_path, monkeypatch) -> None:
    manager = AllianzRenewalManager(settings(tmp_path))

    def fake_popen(*args, **kwargs):
        return FakeProcess(pid=20_100)

    monkeypatch.setattr(allianz_module.subprocess, "Popen", fake_popen)

    status = manager.start()

    assert status.status == "running"
    assert "Gestão → Financeiro → Gestão de Parcelas" in status.message


def test_forcar_expiracao_allianz(tmp_path) -> None:
    manager = AllianzRenewalManager(settings(tmp_path))
    manager.settings.allianz_state_path.write_text("{}", encoding="utf-8")
    manager.result_path.write_text("{}", encoding="utf-8")

    assert manager.force_expire() is True
    assert not manager.settings.allianz_state_path.exists()
    assert not manager.result_path.exists()
    assert manager.force_expire() is False


def test_wait_timeout_allianz_encerra_worker_e_permite_nova_tentativa(
    tmp_path, monkeypatch
) -> None:
    manager = AllianzRenewalManager(settings(tmp_path))
    spawned: list[FakeProcess] = []
    killed: list[tuple] = []

    def fake_popen(*args, **kwargs):
        process = FakeProcess(pid=21_000 + len(spawned))
        spawned.append(process)
        return process

    monkeypatch.setattr(allianz_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(allianz_module, "credentials_available_allianz", lambda settings: True)
    monkeypatch.setattr(
        allianz_module,
        "terminate_worker",
        lambda pid, **kwargs: killed.append((pid, kwargs)) or True,
    )

    first = manager.start(auto=True)
    assert first.status == "running"

    timed_out = manager.wait(timeout=0)

    assert timed_out.status == "error"
    assert "tempo esgotado" in timed_out.message
    assert killed and killed[0][0] == spawned[0].pid
    assert manager.status().status == "error"

    second = manager.start(auto=True)
    assert second.status == "running"
    assert len(spawned) == 2
