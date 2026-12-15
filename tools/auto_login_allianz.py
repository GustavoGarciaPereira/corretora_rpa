#!/usr/bin/env python3
"""Login automático e renovação assistida da sessão da Allianz.

Usa `ALLIANZ_LOGIN`/`ALLIANZ_LOGIN_PASSWORD` (env) ou keyring. O formulário da
Allianz é uma página única (`username`/`password`); depois do login, valida a
tela legada de Parcelas Inadimplentes e salva o `state.json`. Com fallback
manual habilitado, mantém o navegador aberto para o operador concluir.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from playwright.async_api import async_playwright

from corretor.application.logic import redact_urls
from corretor.infrastructure.allianz_login import (
    has_legacy_table,
    has_login_form,
    is_allianz_checksum_error,
    is_allianz_private_url,
    open_allianz_legacy_app,
    wait_for_private_area,
)
from corretor.infrastructure.config import Settings
from corretor.infrastructure.credentials import (
    CredentialsError,
    resolve_allianz_credentials,
)
from corretor.infrastructure.file_security import (
    apply_private_umask,
    ensure_private_dir,
    secure_file,
    write_private_atomic,
)


def write_result(
    result_path: Path,
    status: str,
    message: str,
    started_at: datetime,
) -> None:
    document = {
        "status": status,
        "message": redact_urls(message),
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
    }
    write_private_atomic(
        result_path,
        json.dumps(document, ensure_ascii=False, indent=2),
    )


def _clear_screenshot(result_path: Path) -> None:
    result_path.with_suffix(".png").unlink(missing_ok=True)


async def _capture_screenshot(
    page,
    result_path: Path,
    *,
    credentials_entered: bool,
) -> str:
    if credentials_entered:
        return ""
    screenshot_path = result_path.with_suffix(".png")
    ensure_private_dir(result_path.parent)
    try:
        await page.screenshot(path=str(screenshot_path), full_page=True)
    except Exception:  # noqa: BLE001
        return ""
    secure_file(screenshot_path)
    return str(screenshot_path)


async def _save_state(context, state_path: Path) -> None:
    ensure_private_dir(state_path.parent)
    temporary = state_path.with_suffix(state_path.suffix + ".tmp")
    await context.storage_state(path=str(temporary))
    secure_file(temporary)
    os.replace(temporary, state_path)
    secure_file(state_path)


async def _save_success(
    context,
    state_path: Path,
    result_path: Path,
    started_at: datetime,
) -> int:
    await _save_state(context, state_path)
    _clear_screenshot(result_path)
    write_result(
        result_path,
        "success",
        "login concluído; sessão salva",
        started_at,
    )
    return 0


async def _fill_login(page, login: str, password: str) -> bool:
    user = page.locator("input[name='username']")
    secret = page.locator("input[name='password']")
    if not await user.count() or not await secret.count():
        return False
    await user.first.fill(login)
    await secret.first.fill(password)
    button = page.get_by_role("button", name="Iniciar sessão", exact=True)
    if not await button.count():
        button = page.get_by_role("button", name="Entrar", exact=True)
    if not await button.count():
        return False
    await button.first.click()
    return True


async def _wait_login_done(page, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not await has_login_form(page):
            return True
        await page.wait_for_timeout(500)
    return False


async def _wait_login_or_private(page, timeout_s: float) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if await has_login_form(page):
            return "login"
        if is_allianz_private_url(page.url):
            return "private"
        await page.wait_for_timeout(500)
    return "unknown"


async def auto_login(args: argparse.Namespace) -> int:
    apply_private_umask()
    started_at = datetime.now(UTC)
    result_path = Path(args.result).expanduser()
    state_path = Path(args.state).expanduser()
    ensure_private_dir(state_path.parent)
    ensure_private_dir(result_path.parent)
    _clear_screenshot(result_path)
    credentials_entered = False

    settings = Settings()
    try:
        credentials = resolve_allianz_credentials(settings)
    except CredentialsError as exc:
        write_result(result_path, "credentials", str(exc), started_at)
        return 2

    manual_fallback_s = max(0, int(settings.allianz_auto_login_manual_fallback_s))
    headless = settings.allianz_auto_login_headless
    if manual_fallback_s > 0:
        if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
            write_result(
                result_path,
                "error",
                "fallback manual requer DISPLAY; use a máquina do operador ou Xvfb/noVNC",
                started_at,
            )
            return 2
        headless = False

    try:
        async with async_playwright() as playwright:
            try:
                browser = await playwright.chromium.launch(headless=headless, channel="chrome")
            except Exception:  # noqa: BLE001
                browser = await playwright.chromium.launch(headless=headless)
            context_kwargs = {
                "locale": "pt-BR",
                "timezone_id": "America/Sao_Paulo",
                "viewport": {"width": 1440, "height": 900},
            }
            if state_path.exists():
                context_kwargs["storage_state"] = str(state_path)
            context = await browser.new_context(**context_kwargs)
            page = await context.new_page()
            stage = "abrindo o portal"
            try:
                await page.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
                stage = "aguardando a tela de login"
                area = await _wait_login_or_private(page, args.timeout)
                if area == "unknown":
                    screenshot = await _capture_screenshot(
                        page,
                        result_path,
                        credentials_entered=credentials_entered,
                    )
                    message = "a tela de login ou a área privada da SPA não carregou"
                    if screenshot:
                        message += f"; screenshot: {screenshot}"
                    write_result(result_path, "error", message, started_at)
                    return 5
                credentials_entered = True
                if area == "login":
                    stage = "preenchendo usuário e senha"
                    if not await _fill_login(page, credentials.login, credentials.password):
                        write_result(
                            result_path,
                            "error",
                            "campos de usuário/senha não encontrados",
                            started_at,
                        )
                        return 5
                    stage = "aguardando o login"
                    if not await _wait_login_done(page, args.timeout):
                        write_result(
                            result_path,
                            "error",
                            "login não concluiu; verifique credenciais/captcha",
                            started_at,
                        )
                        return 5

                stage = "aguardando a área privada da SPA"
                if not await wait_for_private_area(page, args.timeout):
                    screenshot = await _capture_screenshot(
                        page,
                        result_path,
                        credentials_entered=credentials_entered,
                    )
                    message = "login não concluiu; a área privada da SPA não carregou"
                    if screenshot:
                        message += f"; screenshot: {screenshot}"
                    write_result(result_path, "error", message, started_at)
                    return 5

                write_result(
                    result_path,
                    "running",
                    "login concluído; abrindo a tela legada pelo handshake do portal",
                    started_at,
                )

                stage = "abrindo a tela legada pelo handshake do portal"
                if await open_allianz_legacy_app(page, timeout_s=args.timeout):
                    return await _save_success(context, state_path, result_path, started_at)

                if manual_fallback_s <= 0:
                    screenshot = await _capture_screenshot(
                        page,
                        result_path,
                        credentials_entered=credentials_entered,
                    )
                    message = (
                        "não foi possível abrir a tela legada pelo menu da SPA; "
                        "use a renovação manual e abra Gestão → Financeiro → "
                        "Gestão de Parcelas"
                    )
                    if screenshot:
                        message += f"; screenshot: {screenshot}"
                    write_result(result_path, "error", message, started_at)
                    return 5

                write_result(
                    result_path,
                    "running",
                    "login concluído; abra Gestão → Financeiro → Gestão de Parcelas no navegador",
                    started_at,
                )
                stage = "aguardando a abertura manual da tela legada"
                deadline = time.monotonic() + manual_fallback_s
                checksum_notice = False
                while time.monotonic() < deadline:
                    if await has_legacy_table(page):
                        return await _save_success(context, state_path, result_path, started_at)
                    if not checksum_notice and await is_allianz_checksum_error(page):
                        checksum_notice = True
                        write_result(
                            result_path,
                            "running",
                            "a tela legada exige entrada pelo menu da SPA; "
                            "abra Gestão → Financeiro → Gestão de Parcelas",
                            started_at,
                        )
                    await page.wait_for_timeout(2000)

                screenshot = await _capture_screenshot(
                    page,
                    result_path,
                    credentials_entered=credentials_entered,
                )
                message = (
                    "tempo esgotado aguardando a abertura de "
                    "Gestão → Financeiro → Gestão de Parcelas"
                )
                if screenshot:
                    message += f"; screenshot: {screenshot}"
                write_result(result_path, "error", message, started_at)
                return 5
            except Exception as exc:  # noqa: BLE001
                screenshot = await _capture_screenshot(
                    page,
                    result_path,
                    credentials_entered=credentials_entered,
                )
                message = f"falha no login da Allianz em {stage} ({exc.__class__.__name__})"
                if screenshot:
                    message += f"; screenshot: {screenshot}"
                write_result(result_path, "error", message, started_at)
                return 1
            finally:
                await context.close()
                await browser.close()
    except Exception as exc:  # noqa: BLE001
        write_result(
            result_path,
            "error",
            f"falha no login da Allianz ({exc.__class__.__name__})",
            started_at,
        )
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Login automático Allianz")
    parser.add_argument("--state", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--timeout", type=int, default=120)
    return parser


if __name__ == "__main__":
    raise SystemExit(asyncio.run(auto_login(build_parser().parse_args())))
