from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from corretor.application.logic import redact_urls

from .config import Settings
from .credentials import credentials_available_allianz
from .file_security import ensure_private_dir, write_private_atomic
from .renewal import LOGIN_FAILURE_STATUSES, RenewalStatus, pid_alive, terminate_worker
from .subprocess_env import ALLIANZ_CREDENTIAL_KEYS, build_subprocess_env

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class AllianzRenewalManager:
    """Orquestra a renovação assistida da sessão da Allianz."""

    WORKER_MARKERS = ("auto_login_allianz.py", "renew_allianz.py")

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.result_path = settings.allianz_state_path.parent / "allianz-renewal.json"
        self._process: subprocess.Popen | None = None
        self._started_at: datetime | None = None
        self._lock = threading.Lock()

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
                self.settings.session_renewal_timeout_s,
                self.settings.allianz_auto_login_timeout_s,
            )
            + self.settings.allianz_auto_login_manual_fallback_s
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
        terminated = terminate_worker(pid, markers=self.WORKER_MARKERS, trusted=trusted)
        if matched is not None:
            wait = getattr(matched, "wait", None)
            if callable(wait):
                with suppress(Exception):
                    wait(timeout=3)
            self._process = None
        return terminated

    def status(self) -> RenewalStatus:
        if not self.settings.session_renewal_enabled:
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
        if age >= self.settings.allianz_auto_login_cooldown_s:
            return None
        return result

    def auto_available(self) -> bool:
        return (
            self.settings.session_renewal_enabled
            and self.settings.allianz_auto_login_enabled
            and credentials_available_allianz(self.settings)
        )

    def force_expire(self) -> bool:
        with self._lock:
            self._terminate_active()
            existed = self.settings.allianz_state_path.exists()
            self.settings.allianz_state_path.unlink(missing_ok=True)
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
            else self.settings.allianz_auto_login_timeout_s
            + self.settings.allianz_auto_login_manual_fallback_s
            + 60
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
                if not self.settings.allianz_auto_login_enabled:
                    return self._write(
                        "error",
                        "login automático desabilitado; use a renovação manual",
                    )
                if not credentials_available_allianz(self.settings):
                    return self._write(
                        "credentials",
                        "credenciais da Allianz não configuradas; cadastre no cofre "
                        "ou no .env local",
                    )
                script = "auto_login_allianz.py"
                if self.settings.allianz_auto_login_manual_fallback_s > 0:
                    message = (
                        "tentando login automático; se precisar, conclua o login e "
                        "abra Gestão → Financeiro → Gestão de Parcelas no navegador"
                    )
                else:
                    message = (
                        "tentando login automático em background; se houver captcha/MFA, "
                        "renove manualmente"
                    )
            else:
                script = "renew_allianz.py"
                message = (
                    "abrindo navegador; faça o login e aguarde a abertura automática "
                    "do legado; se não abrir, use Gestão → Financeiro → "
                    "Gestão de Parcelas"
                )

            ensure_private_dir(self.result_path.parent)
            self.result_path.unlink(missing_ok=True)
            self.result_path.with_suffix(".png").unlink(missing_ok=True)
            started_at = datetime.now(UTC)
            self._started_at = started_at
            self._write("running", message, started_at=started_at)

            command = [
                sys.executable,
                str(PROJECT_ROOT / "tools" / script),
                "--state",
                str(self.settings.allianz_state_path),
                "--result",
                str(self.result_path),
                "--url",
                self.settings.allianz_login_url,
                "--timeout",
                str(
                    self.settings.allianz_auto_login_timeout_s
                    if auto
                    else self.settings.session_renewal_timeout_s
                ),
            ]
            try:
                credential_keys = (
                    ALLIANZ_CREDENTIAL_KEYS
                    if auto and self.settings.allianz_credential_source == "env"
                    else ()
                )
                self._process = subprocess.Popen(
                    command,
                    cwd=str(PROJECT_ROOT),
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


__all__ = ["AllianzRenewalManager"]
