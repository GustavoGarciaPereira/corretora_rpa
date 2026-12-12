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
import contextlib
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from playwright.async_api import async_playwright

from corretor.infrastructure.allianz_login import (
    has_legacy_table,
    has_login_form,
    wait_for_legacy_table,
)
from corretor.infrastructure.config import Settings
from corretor.infrastructure.credentials import (
    CredentialsError,
    resolve_allianz_credentials,
)


def write_result(
    result_path: Path,
    status: str,
    message: str,
    started_at: datetime,
) -> None:
    result_path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "status": status,
        "message": message,
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
    }
    temporary = result_path.with_suffix(result_path.suffix + ".tmp")
    temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, result_path)


def _clear_screenshot(result_path: Path) -> None:
    result_path.with_suffix(".png").unlink(missing_ok=True)


async def _capture_screenshot(page, result_path: Path) -> str:
    screenshot_path = result_path.with_suffix(".png")
    try:
        await page.screenshot(path=str(screenshot_path), full_page=True)
    except Exception:  # noqa: BLE001
        return ""
    return str(screenshot_path)


async def _save_state(context, state_path: Path) -> None:
    temporary = state_path.with_suffix(state_path.suffix + ".tmp")
    await context.storage_state(path=str(temporary))
    os.replace(temporary, state_path)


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


async def _try_legacy(page, legacy_url: str, timeout_s: float) -> bool:
    if await has_legacy_table(page):
        return True
    try:
        await page.goto(legacy_url, wait_until="domcontentloaded", timeout=int(timeout_s * 1000))
    except Exception:  # noqa: BLE001
        return False
    return await wait_for_legacy_table(page, timeout_s)


async def auto_login(args: argparse.Namespace) -> int:
    started_at = datetime.now(UTC)
    result_path = Path(args.result).expanduser()
    state_path = Path(args.state).expanduser()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    _clear_screenshot(result_path)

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
                state_saved = False
                if await has_login_form(page):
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
                    # Salva cedo: se a janela fechar durante a validação, a
                    # sessão de login não é perdida.
                    await _save_state(context, state_path)
                    state_saved = True
                    write_result(
                        result_path,
                        "running",
                        "login concluído; validando a tela legada",
                        started_at,
                    )

                stage = "validando a tela de Parcelas Inadimplentes"
                if await _try_legacy(page, settings.allianz_legacy_url, args.timeout):
                    return await _save_success(context, state_path, result_path, started_at)

                if manual_fallback_s <= 0:
                    screenshot = await _capture_screenshot(page, result_path)
                    message = "não foi possível carregar a tela de Parcelas Inadimplentes"
                    if state_saved:
                        message += "; o state.json foi salvo após o login"
                    if screenshot:
                        message += f"; screenshot: {screenshot}"
                    write_result(result_path, "error", message, started_at)
                    return 5

                write_result(
                    result_path,
                    "running",
                    "login automático não concluiu; conclua o login no navegador",
                    started_at,
                )
                stage = "aguardando a conclusão manual"
                deadline = time.monotonic() + manual_fallback_s
                while time.monotonic() < deadline:
                    if await has_legacy_table(page):
                        return await _save_success(context, state_path, result_path, started_at)
                    if not await has_login_form(page):
                        with contextlib.suppress(Exception):
                            await page.goto(
                                settings.allianz_legacy_url,
                                wait_until="domcontentloaded",
                                timeout=30_000,
                            )
                    await page.wait_for_timeout(2000)

                screenshot = await _capture_screenshot(page, result_path)
                message = "tempo esgotado aguardando a conclusão manual"
                if state_saved:
                    message += "; o state.json foi salvo após o login"
                if screenshot:
                    message += f"; screenshot: {screenshot}"
                write_result(result_path, "error", message, started_at)
                return 5
            except Exception as exc:  # noqa: BLE001
                screenshot = await _capture_screenshot(page, result_path)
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
