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

from .config import Settings
from .credentials import credentials_available
from .file_security import ensure_private_dir, write_private_atomic
from .subprocess_env import BRADESCO_CREDENTIAL_KEYS, build_subprocess_env

PROJECT_ROOT = Path(__file__).resolve().parents[3]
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
    """Encerra o worker e seus filhos (Chrome/Xvfb) pelo grupo de processos.

    ``trusted`` só pode ser usado para um PID que este processo acabou de
    criar com ``start_new_session=True``. Para PIDs lidos de arquivo (após
    restart), exige que o cmdline contenha um dos marcadores dos scripts de
    renovação, evitando matar um processo que herdou o mesmo PID.
    """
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
    """Orquestra o processo de renovação assistida da sessão do Bradesco."""

    WORKER_MARKERS = ("auto_login_bradesco.py", "renew_bradesco.py")

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.result_path = settings.bradesco_state_path.parent / "bradesco-renewal.json"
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
                self.settings.bradesco_auto_login_timeout_s,
            )
            + self.settings.bradesco_auto_login_manual_fallback_s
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
            # Uma renovação bem-sucedida não deve deixar o screenshot de uma
            # falha anterior (que pode conter CPF/CNPJ) no disco.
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
        """Última falha automática ainda dentro da janela de cooldown."""
        result = self._read()
        if result is None or result.status not in LOGIN_FAILURE_STATUSES:
            return None
        if result.finished_at is None:
            return None
        age = (datetime.now(UTC) - result.finished_at).total_seconds()
        if age >= self.settings.bradesco_auto_login_cooldown_s:
            return None
        return result

    def auto_available(self) -> bool:
        return (
            self.settings.session_renewal_enabled
            and self.settings.bradesco_auto_login_enabled
            and credentials_available(self.settings)
        )

    def force_expire(self) -> bool:
        """Invalida a sessão salva para simular a expiração no portal."""
        with self._lock:
            self._terminate_active()
            existed = self.settings.bradesco_state_path.exists()
            self.settings.bradesco_state_path.unlink(missing_ok=True)
            self.result_path.unlink(missing_ok=True)
            self.result_path.with_suffix(".png").unlink(missing_ok=True)
            self._process = None
            self._started_at = None
            return existed

    def stop(self, message: str = "renovação interrompida") -> RenewalStatus:
        """Encerra o worker ativo e deixa o estado recuperável."""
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
        """Limpa workers antigos na subida do painel (pid morto ou expirado)."""
        return self.status()

    def wait(self, timeout: float | None = None) -> RenewalStatus:
        # O worker pode gastar até ~30s na página inicial e ~10s no botão
        # Continuar antes de iniciar o loop de login; o buffer evita declarar
        # timeout enquanto o navegador ainda está trabalhando.
        deadline = time.monotonic() + (
            timeout
            if timeout is not None
            else self.settings.bradesco_auto_login_timeout_s
            + self.settings.bradesco_auto_login_manual_fallback_s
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
                if not self.settings.bradesco_auto_login_enabled:
                    return self._write(
                        "error",
                        "login automático desabilitado; use a renovação manual",
                    )
                if not credentials_available(self.settings):
                    return self._write(
                        "credentials",
                        "credenciais não configuradas; cadastre no cofre "
                        "(corretor credentials set bradesco)",
                    )
                script = "auto_login_bradesco.py"
                if self.settings.bradesco_auto_login_manual_fallback_s > 0:
                    message = "tentando login automático; se precisar, conclua o login no navegador"
                else:
                    message = (
                        "tentando login automático em background; se houver captcha/MFA, "
                        "renove manualmente"
                    )
            else:
                script = "renew_bradesco.py"
                message = "abrindo navegador; faça o login manual no portal"

            ensure_private_dir(self.result_path.parent)
            self.result_path.unlink(missing_ok=True)
            # Screenshots de falhas anteriores podem conter CPF/CNPJ; não
            # devem sobreviver a uma nova tentativa nem a um login bem-sucedido.
            self.result_path.with_suffix(".png").unlink(missing_ok=True)
            started_at = datetime.now(UTC)
            self._started_at = started_at
            self._write("running", message, started_at=started_at)

            command = [
                sys.executable,
                str(PROJECT_ROOT / "tools" / script),
                "--state",
                str(self.settings.bradesco_state_path),
                "--result",
                str(self.result_path),
                "--url",
                self.settings.bradesco_login_url,
                "--timeout",
                str(
                    self.settings.bradesco_auto_login_timeout_s
                    if auto
                    else self.settings.session_renewal_timeout_s
                ),
            ]
            try:
                credential_keys = (
                    BRADESCO_CREDENTIAL_KEYS
                    if auto and self.settings.bradesco_credential_source == "env"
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

            # Se o worker ainda não terminou, registra o PID para detectar processo
            # órfão após reload/restart do servidor.
            current = self._read()
            if current is not None and current.status == "running":
                self._write(
                    "running",
                    message,
                    started_at=started_at,
                    pid=self._process.pid,
                )
            return self.status()
