#!/usr/bin/env python3
"""Renovação assistida da sessão da Allianz.

Abre o navegador visível, espera o operador concluir o login e salva o
`state.json` quando a tela legada de Parcelas Inadimplentes carregar.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import time
from datetime import UTC, datetime
from pathlib import Path

from playwright.async_api import async_playwright

from corretor.infrastructure.allianz_login import (
    has_legacy_table,
    has_login_form,
    is_allianz_checksum_error,
    is_allianz_private_url,
    open_allianz_legacy_app,
)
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
            "DISPLAY não configurado; execute na máquina do operador ou use Xvfb/noVNC",
            started_at,
        )
        return 2

    menu_hint = "Gestão → Financeiro → Gestão de Parcelas"
    try:
        async with async_playwright() as playwright:
            browser = await launch_browser(playwright, headless=False)
            context = await new_context(browser, state_path)
            page = await context.new_page()
            checksum_notice = False
            menu_attempted = False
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
                            write_result(result_path, "error", message, started_at)
                            return 1
                        page = open_pages[-1]
                    if await has_legacy_table(page):
                        return await save_success(
                            context,
                            state_path,
                            result_path,
                            started_at,
                            "login concluído; sessão salva",
                        )
                    if await has_login_form(page):
                        login_seen = True
                    elif login_seen and not menu_attempted and is_allianz_private_url(page.url):
                        # O login não é salvo ainda: o state.json só é
                        # publicado depois que a tela legada carrega.
                        menu_attempted = True
                        write_result(
                            result_path,
                            "running",
                            "login concluído; abrindo a tela legada automaticamente",
                            started_at,
                        )
                        with contextlib.suppress(Exception):
                            await open_allianz_legacy_app(page, timeout_s=45)
                    elif (
                        not login_seen
                        and not menu_attempted
                        and time.monotonic() - started > 15
                        and is_allianz_private_url(page.url)
                    ):
                        # Já pode estar logado por um state válido; tenta o menu
                        # uma única vez e depois deixa o operador assumir.
                        menu_attempted = True
                        with contextlib.suppress(Exception):
                            await open_allianz_legacy_app(page, timeout_s=45)

                    if not checksum_notice and await is_allianz_checksum_error(page):
                        checksum_notice = True
                        write_result(
                            result_path,
                            "running",
                            "a tela legada exige entrada pelo menu da SPA; "
                            f"volte ao portal e abra {menu_hint}",
                            started_at,
                        )

                    await page.wait_for_timeout(2000)

                message = f"tempo esgotado aguardando o login e a abertura de {menu_hint}"
                write_result(result_path, "error", message, started_at)
                return 5
            except Exception as exc:  # noqa: BLE001
                if exc.__class__.__name__ == "TargetClosedError":
                    message = "navegador foi fechado; tente novamente sem fechar a janela"
                    write_result(result_path, "error", message, started_at)
                    return 1
                message = f"falha na renovação da Allianz ({exc.__class__.__name__})"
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
    return build_worker_parser("Renovação manual Allianz", default_timeout=600)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(renew(build_parser().parse_args())))
