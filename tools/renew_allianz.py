#!/usr/bin/env python3
"""Renovação assistida da sessão da Allianz.

Abre o navegador visível, espera o operador concluir o login e salva o
`state.json` quando a tela legada de Parcelas Inadimplentes carregar.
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


async def renew(args: argparse.Namespace) -> int:
    started_at = datetime.now(UTC)
    result_path = Path(args.result).expanduser()
    state_path = Path(args.state).expanduser()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    _clear_screenshot(result_path)

    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        write_result(
            result_path,
            "error",
            "DISPLAY não configurado; execute na máquina do operador ou use Xvfb/noVNC",
            started_at,
        )
        return 2

    settings = Settings()
    try:
        async with async_playwright() as playwright:
            try:
                browser = await playwright.chromium.launch(headless=False, channel="chrome")
            except Exception:  # noqa: BLE001
                browser = await playwright.chromium.launch(headless=False)
            context_kwargs = {
                "locale": "pt-BR",
                "timezone_id": "America/Sao_Paulo",
                "viewport": {"width": 1440, "height": 900},
            }
            if state_path.exists():
                context_kwargs["storage_state"] = str(state_path)
            context = await browser.new_context(**context_kwargs)
            page = await context.new_page()
            state_saved = False
            try:
                await page.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
                deadline = time.monotonic() + args.timeout
                started = time.monotonic()
                login_seen = False
                while time.monotonic() < deadline:
                    if page.is_closed():
                        open_pages = [item for item in context.pages if not item.is_closed()]
                        if not open_pages:
                            message = "navegador foi fechado; tente novamente sem fechar a janela"
                            if state_saved:
                                message += "; o state.json foi salvo antes do fechamento"
                            write_result(result_path, "error", message, started_at)
                            return 1
                        page = open_pages[-1]
                    if await has_legacy_table(page):
                        await _save_state(context, state_path)
                        _clear_screenshot(result_path)
                        write_result(
                            result_path,
                            "success",
                            "login concluído; sessão salva",
                            started_at,
                        )
                        return 0
                    if await has_login_form(page):
                        login_seen = True
                    elif login_seen:
                        if not state_saved:
                            # Salva cedo: se a janela fechar na validação, a
                            # sessão de login não é perdida.
                            await _save_state(context, state_path)
                            state_saved = True
                            write_result(
                                result_path,
                                "running",
                                "login concluído; validando a tela legada",
                                started_at,
                            )
                        with contextlib.suppress(Exception):
                            await page.goto(
                                settings.allianz_legacy_url,
                                wait_until="domcontentloaded",
                                timeout=30_000,
                            )
                        if await wait_for_legacy_table(page, 10):
                            await _save_state(context, state_path)
                            _clear_screenshot(result_path)
                            write_result(
                                result_path,
                                "success",
                                "login concluído; sessão salva",
                                started_at,
                            )
                            return 0
                    elif time.monotonic() - started > 15:
                        # Pode já estar logado por um state válido; tenta a
                        # tela legada sem exigir o formulário.
                        with contextlib.suppress(Exception):
                            await page.goto(
                                settings.allianz_legacy_url,
                                wait_until="domcontentloaded",
                                timeout=30_000,
                            )
                        if await wait_for_legacy_table(page, 5):
                            await _save_state(context, state_path)
                            _clear_screenshot(result_path)
                            write_result(
                                result_path,
                                "success",
                                "login concluído; sessão salva",
                                started_at,
                            )
                            return 0
                    await page.wait_for_timeout(2000)

                screenshot = await _capture_screenshot(page, result_path)
                message = "tempo esgotado aguardando o login manual"
                if state_saved:
                    message += "; o state.json foi salvo após o login"
                if screenshot:
                    message += f"; screenshot: {screenshot}"
                write_result(result_path, "error", message, started_at)
                return 5
            except Exception as exc:  # noqa: BLE001
                if exc.__class__.__name__ == "TargetClosedError":
                    message = "navegador foi fechado; tente novamente sem fechar a janela"
                    if state_saved:
                        message += "; o state.json foi salvo antes do fechamento"
                    write_result(result_path, "error", message, started_at)
                    return 1
                screenshot = await _capture_screenshot(page, result_path)
                message = f"falha na renovação da Allianz ({exc.__class__.__name__})"
                if state_saved:
                    message += "; o state.json foi salvo após o login"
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
            f"falha na renovação da Allianz ({exc.__class__.__name__})",
            started_at,
        )
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Renovação manual Allianz")
    parser.add_argument("--state", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--timeout", type=int, default=600)
    return parser


if __name__ == "__main__":
    raise SystemExit(asyncio.run(renew(build_parser().parse_args())))
