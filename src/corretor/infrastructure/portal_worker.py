"""Utilitários compartilhados pelos scripts de sessão em `tools/`.

Os workers de renovação e login automático rodam como processos separados e
precisam do mesmo contrato de arquivo de resultado, screenshot, contexto de
navegador e gravação atômica do `storage_state`. Manter esse contrato aqui
evita que cada adaptador reimplemente (e divirja em) segurança e formato.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from corretor.application.logic import redact_urls

from .file_security import (
    apply_private_umask,
    ensure_private_dir,
    secure_file,
    write_private_atomic,
)


def build_worker_parser(description: str, *, default_timeout: int) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--state", required=True, help="caminho do storage_state.json")
    parser.add_argument("--result", required=True, help="arquivo de resultado JSON")
    parser.add_argument("--url", required=True, help="URL de login/entrada do portal")
    parser.add_argument(
        "--timeout",
        type=int,
        default=default_timeout,
        help="tempo máximo de espera em segundos",
    )
    return parser


def prepare_worker(result_path: Path, state_path: Path) -> None:
    """Aplica permissões privadas, cria diretórios e limpa screenshot antigo."""
    apply_private_umask()
    ensure_private_dir(result_path.parent)
    ensure_private_dir(state_path.parent)
    clear_screenshot(result_path)


def clear_screenshot(result_path: Path) -> None:
    result_path.with_suffix(".png").unlink(missing_ok=True)


def write_result(
    result_path: Path,
    status: str,
    message: str,
    started_at: datetime,
    **extra: object,
) -> None:
    document = {
        "status": status,
        "message": redact_urls(message),
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        **extra,
    }
    write_private_atomic(
        result_path,
        json.dumps(document, ensure_ascii=False, indent=2),
    )


def missing_display() -> bool:
    return sys.platform.startswith("linux") and not os.environ.get("DISPLAY")


async def capture_screenshot(
    page,
    result_path: Path,
    *,
    credentials_entered: bool,
) -> str:
    """Captura screenshot de falha somente antes de credenciais serem digitadas."""
    if credentials_entered:
        return ""
    screenshot_path = result_path.with_suffix(".png")
    ensure_private_dir(result_path.parent)
    try:
        await page.screenshot(path=str(screenshot_path), full_page=True)
    except Exception:  # noqa: BLE001 - screenshot é diagnóstico opcional
        return ""
    secure_file(screenshot_path)
    return str(screenshot_path)


async def launch_browser(playwright, *, headless: bool):
    """Abre o Chrome do sistema; sem ele instalado, cai no Chromium empacotado."""
    try:
        return await playwright.chromium.launch(headless=headless, channel="chrome")
    except Exception:  # noqa: BLE001 - fallback intencional entre navegadores
        return await playwright.chromium.launch(headless=headless)


async def new_context(browser, state_path: Path):
    context_kwargs: dict[str, object] = {
        "locale": "pt-BR",
        "timezone_id": "America/Sao_Paulo",
        "viewport": {"width": 1440, "height": 900},
    }
    if state_path.exists():
        context_kwargs["storage_state"] = str(state_path)
    return await browser.new_context(**context_kwargs)


async def save_state(context, state_path: Path) -> None:
    """Grava o storage_state de forma atômica e com permissão privada."""
    ensure_private_dir(state_path.parent)
    temporary = state_path.with_suffix(state_path.suffix + ".tmp")
    await context.storage_state(path=str(temporary))
    secure_file(temporary)
    os.replace(temporary, state_path)
    secure_file(state_path)


async def save_success(
    context,
    state_path: Path,
    result_path: Path,
    started_at: datetime,
    message: str,
    **extra: object,
) -> int:
    await save_state(context, state_path)
    clear_screenshot(result_path)
    write_result(result_path, "success", message, started_at, **extra)
    return 0
