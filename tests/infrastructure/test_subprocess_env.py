from __future__ import annotations

from pydantic import SecretStr

from corretor.infrastructure import allianz_renewal as allianz_module
from corretor.infrastructure import renewal as renewal_module
from corretor.infrastructure.allianz_renewal import AllianzRenewalManager
from corretor.infrastructure.config import Settings
from corretor.infrastructure.renewal import SessionRenewalManager
from corretor.infrastructure.subprocess_env import build_subprocess_env


def test_build_subprocess_env_nao_herda_segredos(monkeypatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("SEGREDO_NAO_PASSAR", "top-secret")
    monkeypatch.setenv("BRADESCO_LOGIN_PASSWORD", "senha-bradesco")
    monkeypatch.setenv("ALLIANZ_LOGIN_PASSWORD", "senha-allianz")

    minimal = build_subprocess_env()
    assert minimal["PATH"] == "/usr/bin"
    assert minimal["DISPLAY"] == ":0"
    assert "SEGREDO_NAO_PASSAR" not in minimal
    assert "BRADESCO_LOGIN_PASSWORD" not in minimal
    assert "ALLIANZ_LOGIN_PASSWORD" not in minimal

    only_bradesco = build_subprocess_env(credential_keys=("BRADESCO_LOGIN_PASSWORD",))
    assert only_bradesco["BRADESCO_LOGIN_PASSWORD"] == "senha-bradesco"
    assert "ALLIANZ_LOGIN_PASSWORD" not in only_bradesco
    assert "SEGREDO_NAO_PASSAR" not in only_bradesco


class FakeProcess:
    def __init__(self, pid: int) -> None:
        self.pid = pid

    def poll(self) -> None:
        return None


def test_worker_bradesco_recebe_somente_env_necessario(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("SEGREDO_NAO_PASSAR", "top-secret")
    monkeypatch.setenv("BRADESCO_LOGIN_PASSWORD", "senha-bradesco")
    monkeypatch.setenv("ALLIANZ_LOGIN_PASSWORD", "senha-allianz")
    captured: dict = {}

    def fake_popen(*args, **kwargs):
        captured.update(kwargs)
        return FakeProcess(pid=30_000)

    settings = Settings(
        _env_file=None,
        bradesco_state_path=tmp_path / "bradesco.json",
        session_renewal_enabled=True,
        bradesco_auto_login_enabled=True,
        bradesco_credential_source="env",
        bradesco_login_user="",
        bradesco_login_password=None,
    )
    manager = SessionRenewalManager(settings)
    monkeypatch.setattr(renewal_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(renewal_module, "credentials_available", lambda _settings: True)

    assert manager.start(auto=True).status == "running"
    env = captured["env"]
    assert env["PATH"] == "/usr/bin"
    assert env["DISPLAY"] == ":0"
    assert env["BRADESCO_LOGIN_PASSWORD"] == "senha-bradesco"
    assert "SEGREDO_NAO_PASSAR" not in env
    assert "ALLIANZ_LOGIN_PASSWORD" not in env


def test_worker_bradesco_manual_nao_recebe_credenciais(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("SEGREDO_NAO_PASSAR", "top-secret")
    monkeypatch.setenv("BRADESCO_LOGIN_PASSWORD", "senha-bradesco")
    captured: dict = {}

    def fake_popen(*args, **kwargs):
        captured.update(kwargs)
        return FakeProcess(pid=30_100)

    settings = Settings(
        _env_file=None,
        bradesco_state_path=tmp_path / "bradesco.json",
        session_renewal_enabled=True,
        bradesco_auto_login_enabled=True,
        bradesco_credential_source="env",
    )
    manager = SessionRenewalManager(settings)
    monkeypatch.setattr(renewal_module.subprocess, "Popen", fake_popen)

    assert manager.start(auto=False).status == "running"
    env_manual = captured["env"]
    assert env_manual["PATH"] == "/usr/bin"
    assert "BRADESCO_LOGIN_PASSWORD" not in env_manual
    assert "SEGREDO_NAO_PASSAR" not in env_manual


def test_worker_allianz_recebe_somente_env_necessario(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("SEGREDO_NAO_PASSAR", "top-secret")
    monkeypatch.setenv("ALLIANZ_LOGIN_PASSWORD", "senha-allianz")
    monkeypatch.setenv("BRADESCO_LOGIN_PASSWORD", "senha-bradesco")
    captured: dict = {}

    def fake_popen(*args, **kwargs):
        captured.update(kwargs)
        return FakeProcess(pid=31_000)

    settings = Settings(
        _env_file=None,
        allianz_state_path=tmp_path / "allianz.json",
        session_renewal_enabled=True,
        allianz_auto_login_enabled=True,
        allianz_credential_source="env",
        allianz_login="corretor.teste",
        allianz_login_password=SecretStr("segredo"),
    )
    manager = AllianzRenewalManager(settings)
    monkeypatch.setattr(allianz_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(allianz_module, "credentials_available_allianz", lambda _s: True)

    assert manager.start(auto=True).status == "running"
    env = captured["env"]
    assert env["ALLIANZ_LOGIN_PASSWORD"] == "senha-allianz"
    assert "BRADESCO_LOGIN_PASSWORD" not in env
    assert "SEGREDO_NAO_PASSAR" not in env
