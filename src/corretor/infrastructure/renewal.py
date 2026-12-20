from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from corretor.application.logic import redact_urls

from .config import BASE_DIR, Settings
from .credentials import credentials_available
from .file_security import ensure_private_dir, write_private_atomic
from .session_factory import (
    RenewalProfile,
    credentials_available_for_profile,
    default_profile_for_slug,
)
from .subprocess_env import build_subprocess_env
from .tool_paths import tool_script_path

LOGIN_FAILURE_STATUSES = frozenset({"error", "captcha", "credentials"})


@dataclass(frozen=True, slots=True)
class RenewalStatus:
    status: str  # idle | running | success | error | captcha | credentials | disabled
    message: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    pid: int | None = None


class RenewalError(RuntimeError):
    pass


def pid_alive(pid: int) -> bool:
    """Considera zumbis (Z) como mortos para não prender a renovação."""
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
        state = stat.rsplit(")", 1)[1].strip().split()[0]
    except (OSError, IndexError):
        return True
    return state != "Z"


def _proc_cmdline(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode("utf-8", errors="ignore").strip()


def terminate_worker(
    pid: int,
    *,
    markers: tuple[str, ...] = (),
    trusted: bool = False,
) -> bool:
    """Encerra o worker e seus filhos (Chrome/Xvfb) pelo grupo de processos."""
    if pid <= 0:
        return False
    if not trusted:
        cmdline = _proc_cmdline(pid)
        if not cmdline or not any(marker in cmdline for marker in markers):
            return False
    try:
        pgid = os.getpgid(pid)
    except OSError:
        return False
    try:
        if pgid == pid:
            os.killpg(pgid, signal.SIGTERM)
        else:
            os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.05)
    try:
        if pgid == pid:
            os.killpg(pgid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    return True


class SessionRenewalManager:
    """Orquestra a renovação assistida a partir do perfil declarado no manifest."""

    def __init__(
        self,
        settings: Settings,
        *,
        slug: str = "bradesco",
        profile: RenewalProfile | None = None,
    ) -> None:
        self.settings = settings
        self.profile = profile or default_profile_for_slug(settings, slug)
        self.slug = self.profile.slug
        self.state_path = self.profile.state_path
        self.result_path = self.profile.state_path.parent / f"{self.profile.slug}-renewal.json"
        self._process: subprocess.Popen | None = None
        self._started_at: datetime | None = None
        self._lock = threading.Lock()

    @property
    def manual_command(self) -> str:
        return self.profile.manual_command

    @property
    def manual_hint(self) -> str:
        return self.profile.manual_hint

    def _has_credentials(self) -> bool:
        if self.profile.credential_provider == "bradesco":
            return credentials_available(self.settings)
        return credentials_available_for_profile(self.profile, self.settings)

    def _terminate_worker(
        self,
        pid: int,
        *,
        markers: tuple[str, ...] = (),
        trusted: bool = False,
    ) -> bool:
        return terminate_worker(pid, markers=markers, trusted=trusted)

    def _write(
        self,
        status: str,
        message: str,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        pid: int | None = None,
    ) -> RenewalStatus:
        now = datetime.now(UTC)
        message = redact_urls(message)
        document = {
            "status": status,
            "message": message,
            "started_at": (started_at or now).isoformat(),
            "finished_at": (finished_at or now).isoformat(),
        }
        if pid is not None:
            document["pid"] = pid
        write_private_atomic(
            self.result_path,
            json.dumps(document, ensure_ascii=False, indent=2),
        )
        return RenewalStatus(
            status=status,
            message=message,
            started_at=started_at or now,
            finished_at=finished_at,
            pid=pid,
        )

    def _read(self) -> RenewalStatus | None:
        if not self.result_path.exists():
            return None
        try:
            data = json.loads(self.result_path.read_text(encoding="utf-8"))
            return RenewalStatus(
                status=str(data.get("status", "error")),
                message=redact_urls(str(data.get("message", ""))),
                started_at=(
                    datetime.fromisoformat(data["started_at"]) if data.get("started_at") else None
                ),
                finished_at=(
                    datetime.fromisoformat(data["finished_at"]) if data.get("finished_at") else None
                ),
                pid=int(data["pid"]) if data.get("pid") else None,
            )
        except (OSError, ValueError):
            return RenewalStatus("error", "resultado da renovação inválido")

    def _max_runtime_s(self) -> float:
        return (
            max(
                self.profile.renewal_timeout_s,
                self.profile.auto_login_timeout_s,
            )
            + self.profile.auto_login_manual_fallback_s
            + 60
        )

    def _is_expired(self, started_at: datetime | None) -> bool:
        if started_at is None:
            return False
        age = datetime.now(UTC) - started_at
        return age.total_seconds() > self._max_runtime_s()

    def _terminate_active(self, pid: int | None = None, *, trusted: bool = False) -> bool:
        if pid is None:
            if self._process is not None and self._process.poll() is None:
                pid = self._process.pid
                trusted = True
            else:
                result = self._read()
                if result is not None and result.status == "running" and result.pid is not None:
                    pid = result.pid
        if pid is None:
            return False
        matched = self._process if self._process is not None and self._process.pid == pid else None
        terminated = self._terminate_worker(
            pid, markers=self.profile.worker_markers, trusted=trusted
        )
        if matched is not None:
            wait = getattr(matched, "wait", None)
            if callable(wait):
                with suppress(Exception):
                    wait(timeout=3)
            self._process = None
        return terminated

    def status(self) -> RenewalStatus:
        if not self.profile.renewal_enabled:
            return RenewalStatus(
                "disabled",
                "renovação automática desabilitada; use o comando manual",
            )

        result = self._read()
        if result is not None and result.status == "success":
            self.result_path.with_suffix(".png").unlink(missing_ok=True)
        if result is not None and result.status in {
            "success",
            "error",
            "captcha",
            "credentials",
        }:
            return result

        active_pid: int | None = None
        trusted = False
        message = "navegador aberto; faça o login manual no portal"
        if self._process is not None:
            if self._process.poll() is None:
                active_pid = self._process.pid
                trusted = True
                if result is not None and result.status == "running" and result.message:
                    message = result.message
            elif result is None:
                return RenewalStatus("error", "o processo de renovação encerrou sem resultado")

        if active_pid is None and result is not None and result.status == "running":
            if result.pid is not None:
                if pid_alive(result.pid):
                    active_pid = result.pid
                    message = result.message or message
                else:
                    return RenewalStatus(
                        "error",
                        "o processo de renovação não está mais em execução; tente novamente",
                    )
            else:
                age = (
                    datetime.now(UTC) - result.started_at if result.started_at is not None else None
                )
                if age is not None and age.total_seconds() > 60:
                    return RenewalStatus("error", "renovação anterior expirou; tente novamente")
                return result

        if active_pid is not None:
            started_at = (
                result.started_at
                if result is not None and result.status == "running"
                else self._started_at
            )
            if self._is_expired(started_at):
                self._terminate_active(active_pid, trusted=trusted)
                return self._write(
                    "error",
                    "renovação anterior expirou; tente novamente",
                    started_at=started_at,
                )
            return RenewalStatus(
                "running",
                message,
                started_at=started_at,
                pid=active_pid,
            )

        if result is not None:
            return result

        return RenewalStatus("idle", "pronto para abrir o navegador")

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        return pid_alive(pid)

    def recent_failure(self) -> RenewalStatus | None:
        result = self._read()
        if result is None or result.status not in LOGIN_FAILURE_STATUSES:
            return None
        if result.finished_at is None:
            return None
        age = (datetime.now(UTC) - result.finished_at).total_seconds()
        if age >= self.profile.auto_login_cooldown_s:
            return None
        return result

    def auto_available(self) -> bool:
        return (
            self.profile.renewal_enabled
            and self.profile.auto_login_enabled
            and self._has_credentials()
        )

    def force_expire(self) -> bool:
        with self._lock:
            self._terminate_active()
            existed = self.state_path.exists()
            self.state_path.unlink(missing_ok=True)
            self.result_path.unlink(missing_ok=True)
            self.result_path.with_suffix(".png").unlink(missing_ok=True)
            self._process = None
            self._started_at = None
            return existed

    def stop(self, message: str = "renovação interrompida") -> RenewalStatus:
        with self._lock:
            result = self._read()
            had_process = self._process is not None and self._process.poll() is None
            was_running = result is not None and result.status == "running"
            if had_process:
                self._terminate_active(self._process.pid, trusted=True)
            elif was_running and result is not None and result.pid is not None:
                self._terminate_active(result.pid)
            if had_process or was_running:
                started = result.started_at if result is not None else self._started_at
                self._process = None
                self._started_at = None
                return self._write("error", message, started_at=started)
            if result is not None:
                return result
            return RenewalStatus("idle", "pronto para abrir o navegador")

    def recover(self) -> RenewalStatus:
        return self.status()

    def wait(self, timeout: float | None = None) -> RenewalStatus:
        deadline = time.monotonic() + (
            timeout
            if timeout is not None
            else self.profile.auto_login_timeout_s + self.profile.auto_login_manual_fallback_s + 60
        )
        while time.monotonic() < deadline:
            status = self.status()
            if status.status != "running":
                return status
            time.sleep(1)
        return self.stop("tempo esgotado aguardando a renovação automática")

    def auto_renew(self) -> RenewalStatus:
        status = self.start(auto=True, respect_cooldown=True)
        if status.status == "running":
            status = self.wait()
        return status

    def _start_message(self, auto: bool) -> str:
        if auto:
            if self.profile.auto_login_manual_fallback_s > 0:
                if self.profile.manual_hint:
                    return (
                        "tentando login automático; se precisar, conclua o login "
                        f"no navegador ({self.profile.manual_hint})"
                    )
                return "tentando login automático; se precisar, conclua o login no navegador"
            return (
                "tentando login automático em background; se houver captcha/MFA, renove manualmente"
            )
        if self.profile.manual_hint:
            return f"abrindo navegador; {self.profile.manual_hint}"
        return "abrindo navegador; faça o login manual no portal"

    def start(self, auto: bool = False, *, respect_cooldown: bool = False) -> RenewalStatus:
        with self._lock:
            current = self.status()
            if current.status in {"disabled", "running"}:
                return current
            if auto and respect_cooldown:
                recent = self.recent_failure()
                if recent is not None:
                    return recent

            if auto:
                if not self.profile.auto_login_enabled:
                    return self._write(
                        "error",
                        "login automático desabilitado; use a renovação manual",
                    )
                if not self._has_credentials():
                    return self._write(
                        "credentials",
                        f"credenciais de {self.profile.slug} não configuradas; "
                        "cadastre no cofre ou no .env local",
                    )
                script = self.profile.auto_login_script
            else:
                script = self.profile.renewal_script
            message = self._start_message(auto)

            ensure_private_dir(self.result_path.parent)
            self.result_path.unlink(missing_ok=True)
            self.result_path.with_suffix(".png").unlink(missing_ok=True)
            started_at = datetime.now(UTC)
            self._started_at = started_at
            self._write("running", message, started_at=started_at)

            command = [
                sys.executable,
                str(tool_script_path(script)),
                "--state",
                str(self.state_path),
                "--result",
                str(self.result_path),
                "--url",
                self.profile.login_url,
                "--timeout",
                str(self.profile.auto_login_timeout_s if auto else self.profile.renewal_timeout_s),
            ]
            try:
                credential_keys = (
                    self.profile.credential_env_keys
                    if auto and self.profile.credential_source == "env"
                    else ()
                )
                self._process = subprocess.Popen(
                    command,
                    cwd=str(BASE_DIR),
                    env=build_subprocess_env(credential_keys=credential_keys),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as exc:
                self._process = None
                return self._write(
                    "error",
                    f"não foi possível abrir o navegador ({exc.__class__.__name__})",
                    started_at=started_at,
                )

            current = self._read()
            if current is not None and current.status == "running":
                self._write(
                    "running",
                    message,
                    started_at=started_at,
                    pid=self._process.pid,
                )
            return self.status()
