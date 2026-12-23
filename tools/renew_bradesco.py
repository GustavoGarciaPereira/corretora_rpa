#!/usr/bin/env python3
"""Renovação assistida da sessão do Bradesco.

Abre o navegador visível, espera o login manual e salva o `storage_state`
automaticamente quando a área logada aparecer. O reCAPTCHA/MFA é resolvido
pelo operador; o script não lê, não pede e não grava senha.
"""

from __future__ import annotations

import argparse
import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path

from playwright.async_api import async_playwright

from corretor.infrastructure.bradesco_login import is_logged_in_page
from corretor.infrastructure.portal_worker import (
    build_worker_parser,
    launch_browser,
    missing_display,
    new_context,
    prepare_worker,
    save_success,
    write_result,
)


async def renew(args: argparse.Namespace) -> int:
    started_at = datetime.now(UTC)
    result_path = Path(args.result).expanduser()
    state_path = Path(args.state).expanduser()
    prepare_worker(result_path, state_path)

    if missing_display():
        write_result(
            result_path,
            "error",
            "DISPLAY não configurado; execute a renovação na máquina do operador "
            "ou use um navegador remoto (noVNC).",
            started_at,
        )
        return 2

    try:
        async with async_playwright() as playwright:
            browser = await launch_browser(playwright, headless=False)
            context = await new_context(browser, state_path)
            page = await context.new_page()
            try:
                await page.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
                deadline = time.monotonic() + args.timeout
                logged_in = await is_logged_in_page(page)
                while not logged_in and time.monotonic() < deadline:
                    await page.wait_for_timeout(1000)
                    logged_in = await is_logged_in_page(page)

                if not logged_in:
                    write_result(
                        result_path,
                        "error",
                        "tempo esgotado aguardando o login manual",
                        started_at,
                    )
                    return 3

                return await save_success(
                    context,
                    state_path,
                    result_path,
                    started_at,
                    "sessão renovada e salva automaticamente",
                    state_path=str(state_path),
                )
            finally:
                await context.close()
                await browser.close()
    except Exception as exc:  # noqa: BLE001
        write_result(
            result_path,
            "error",
            f"falha ao renovar a sessão ({exc.__class__.__name__}); tente novamente",
            started_at,
        )
        return 1


def build_parser() -> argparse.ArgumentParser:
    return build_worker_parser("Renovação assistida Bradesco", default_timeout=600)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(renew(build_parser().parse_args())))
