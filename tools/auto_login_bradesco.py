#!/usr/bin/env python3
"""Tentativa de login automático no portal do Bradesco.

Usa credenciais do keyring/Vault ou de variáveis de ambiente injetadas no
processo (nunca argumentos de linha de comando). Se o portal exigir
reCAPTCHA/MFA, não contorna. Com fallback manual habilitado, mantém o navegador
aberto para o operador concluir o login e salva o `state.json` ao final.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from playwright.async_api import async_playwright

from corretor.application.logic import redact_url, redact_urls
from corretor.infrastructure.bradesco_login import digits_only, is_logged_in_page
from corretor.infrastructure.config import Settings
from corretor.infrastructure.credentials import (
    CredentialsError,
    resolve_bradesco_credentials,
)
from corretor.infrastructure.file_security import (
    apply_private_umask,
    ensure_private_dir,
    secure_file,
    write_private_atomic,
)

MANUAL_ATTEMPTS = 3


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


async def _visible(page, selector: str) -> bool:
    element = page.locator(selector)
    return bool(await element.count()) and await element.first.is_visible()


async def _captcha_visible(page) -> bool:
    challenge = page.locator("iframe[src*='recaptcha/api2/bframe']")
    if await challenge.count() and await challenge.first.is_visible():
        return True
    try:
        text = (await page.locator("body").inner_text()).lower()
    except Exception:  # noqa: BLE001
        return False
    return "faça o desafio" in text or "verifique se você é humano" in text


async def _credential_error(page) -> bool:
    messages = page.locator("[data-message][data-show='true']")
    if not await messages.count():
        return False
    text = " ".join(await messages.all_inner_texts()).lower()
    return any(term in text for term in ("inválid", "incorret", "não confere", "não encontrad"))


async def _dismiss_cookies(page) -> bool:
    for name in ("Rejeitar cookies não necessários", "Aceitar cookies"):
        button = page.get_by_role("button", name=name, exact=True)
        if await button.count() and await button.first.is_visible():
            await button.first.click()
            await page.wait_for_timeout(300)
            return True
        text_button = page.get_by_text(name, exact=True)
        if await text_button.count() and await text_button.first.is_visible():
            await text_button.first.click()
            await page.wait_for_timeout(300)
            return True
    for selector in ("#adopt-reject-all-button", "#onetrust-reject-all-handler"):
        button = page.locator(selector)
        if await button.count() and await button.first.is_visible():
            await button.first.click()
            await page.wait_for_timeout(300)
            return True
    return False


async def _ensure_corretor_profile(page) -> None:
    try:
        if not await page.locator("#corretor-login").is_checked():
            await page.locator(".tag_Home_Login_Corretor").click()
    except Exception:  # noqa: BLE001 - o perfil já pode estar selecionado
        pass


async def _fill_initial(page, login: str, on_stage=None) -> bool:
    if on_stage:
        on_stage("localizando campo CPF/CNPJ")
    field = page.locator("#CpfCnpjTelaInicial")
    if not await field.count():
        field = page.get_by_placeholder("Digite aqui seu CPF ou CNPJ")
    if not await field.count():
        return False
    await field.first.wait_for(state="visible", timeout=30_000)
    if on_stage:
        on_stage("clicando no campo CPF/CNPJ")
    await field.first.click()
    await field.first.fill("")
    if on_stage:
        on_stage("digitando CPF/CNPJ")
    await field.first.press_sequentially(login, delay=40)
    await page.wait_for_timeout(250)

    value = (await field.first.input_value()).strip()
    if not digits_only(value):
        await field.first.fill(login)
        await field.first.dispatch_event("input")
        await field.first.dispatch_event("change")
        await page.wait_for_timeout(250)
        value = (await field.first.input_value()).strip()
    if not digits_only(value):
        return False

    button = page.locator("#tag_Home_Login-Continuar")
    if not await button.count():
        button = page.get_by_role("button", name="Continuar", exact=True)
    if not await button.count():
        return False
    if on_stage:
        on_stage("clicando em Continuar")
    await button.first.click()
    # A página de CNPJ navega para o IdP (CPF/senha). Esperar a transição
    # evita que o loop reabra o formulário inicial enquanto ele ainda está
    # no DOM, mas invisível.
    try:
        await page.wait_for_url(
            re.compile(r"https://login\.bradescoseguros\.com\.br/"),
            timeout=20_000,
        )
    except Exception:  # noqa: BLE001 - fluxo pode ser inline
        with contextlib.suppress(Exception):
            await page.wait_for_selector(
                "#input_senha, #senha",
                state="visible",
                timeout=20_000,
            )
    return True


async def _fill_password(page, user: str, password: str, on_stage=None) -> bool:
    if on_stage:
        on_stage("localizando campo de CPF")
    cpf = page.locator("#input_cpf_cnpj")
    if not await cpf.count():
        cpf = page.get_by_label("CPF", exact=False)
    if not await cpf.count():
        return False

    password_field = page.locator("#input_senha")
    if not await password_field.count():
        password_field = page.get_by_label("Senha", exact=False)
    if not await password_field.count():
        return False

    if on_stage:
        on_stage("preenchendo CPF e senha")
    await cpf.first.fill(user)
    await password_field.first.fill(password)
    button = page.locator("#loginButton2")
    if not await button.count():
        button = page.get_by_role("button", name="Entrar", exact=True)
    if not await button.count():
        return False
    if on_stage:
        on_stage("clicando em Entrar")
    await button.first.click()
    return True


async def _fill_first_page_password(page, password: str) -> bool:
    field = page.locator("#senha")
    if not await field.count():
        return False
    await field.first.fill(password)
    button = page.locator("#tag_Home_Login-entrar")
    if not await button.count():
        button = page.get_by_role("button", name="Entrar", exact=True)
    if not await button.count():
        return False
    await button.first.click()
    return True


async def _login_step(page) -> str | None:
    if await is_logged_in_page(page, stabilization_ms=500):
        return "success"
    if await _captcha_visible(page):
        return "captcha"
    if await _credential_error(page):
        return "credentials"
    if await _visible(page, "#input_senha"):
        return "password"
    if await _visible(page, "#senha"):
        return "first_page_password"
    if await _visible(page, "#CpfCnpjTelaInicial"):
        return "initial"
    if await page.get_by_placeholder("Digite aqui seu CPF ou CNPJ").count():
        return "initial"
    return None


async def _wait_for_login_step(page, timeout: float) -> str | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        step = await _login_step(page)
        if step is not None:
            return step
        await page.wait_for_timeout(500)
    return None


def _clear_screenshot(result_path: Path) -> None:
    result_path.with_suffix(".png").unlink(missing_ok=True)


async def _capture_screenshot(
    page,
    result_path: Path,
    *,
    credentials_entered: bool,
) -> str:
    # Depois de digitar CPF/senha (ou abrir o fallback manual) um screenshot
    # full-page pode conter dados pessoais; nesse caso não captura.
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


async def _unexpected_state(
    page,
    result_path: Path,
    started_at: datetime,
    stage: str,
    *,
    credentials_entered: bool = False,
) -> int:
    try:
        title = await page.title()
    except Exception:  # noqa: BLE001
        title = ""
    screenshot = await _capture_screenshot(
        page,
        result_path,
        credentials_entered=credentials_entered,
    )
    details = f"layout inesperado {stage} (URL: {redact_url(page.url)}"
    if title:
        details += f"; título: {title}"
    if screenshot:
        details += f"; screenshot: {screenshot}"
    details += ")"
    write_result(result_path, "error", details, started_at)
    return 5


async def _save_success(
    page,
    context,
    state_path: Path,
    result_path: Path,
    started_at: datetime,
) -> int:
    ensure_private_dir(state_path.parent)
    temporary = state_path.with_suffix(state_path.suffix + ".tmp")
    await context.storage_state(path=str(temporary))
    secure_file(temporary)
    os.replace(temporary, state_path)
    secure_file(state_path)
    _clear_screenshot(result_path)
    write_result(
        result_path,
        "success",
        "login automático concluído; sessão salva",
        started_at,
    )
    return 0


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
        credentials = resolve_bradesco_credentials(settings)
    except CredentialsError as exc:
        write_result(result_path, "credentials", str(exc), started_at)
        return 2

    login = digits_only(credentials.login) or credentials.login
    user = digits_only(credentials.user) or credentials.user

    manual_fallback_s = max(0, int(settings.bradesco_auto_login_manual_fallback_s))
    headless = settings.bradesco_auto_login_headless
    if manual_fallback_s > 0:
        if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
            write_result(
                result_path,
                "error",
                "fallback manual requer DISPLAY; use a máquina do operador ou Xvfb/noVNC",
                started_at,
            )
            return 2
        # O fallback só faz sentido com navegador visível.
        headless = False

    try:
        async with async_playwright() as playwright:
            try:
                browser = await playwright.chromium.launch(headless=headless, channel="chrome")
            except Exception:  # noqa: BLE001 - fallback para Chromium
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
                stage = "fechando o banner de cookies"
                await _dismiss_cookies(page)
                stage = "selecionando o perfil de corretor"
                await _ensure_corretor_profile(page)
                stage = "aguardando a tela de login"

                step = await _wait_for_login_step(page, timeout=30)
                if step is None:
                    return await _unexpected_state(
                        page,
                        result_path,
                        started_at,
                        "na página inicial",
                        credentials_entered=credentials_entered,
                    )

                deadline = time.monotonic() + args.timeout
                manual_deadline: float | None = None
                attempts = {"initial": 0, "password": 0, "first_page_password": 0}

                def set_stage(value: str) -> None:
                    nonlocal stage
                    stage = value

                async def start_manual(reason: str) -> float | None:
                    nonlocal credentials_entered
                    if manual_fallback_s <= 0:
                        return None
                    # O operador pode digitar credenciais no navegador visível.
                    credentials_entered = True
                    write_result(
                        result_path,
                        "running",
                        f"{reason}; conclua o login no navegador",
                        started_at,
                    )
                    return time.monotonic() + manual_fallback_s

                async def fail_manual_or(reason: str, status: str, message: str) -> int | None:
                    nonlocal manual_deadline
                    manual_deadline = await start_manual(reason)
                    if manual_deadline is not None:
                        return None
                    write_result(result_path, status, message, started_at)
                    return 5

                while time.monotonic() < deadline:
                    if step == "success":
                        return await _save_success(
                            page, context, state_path, result_path, started_at
                        )
                    if step == "captcha":
                        failed = await fail_manual_or(
                            "captcha/MFA detectado",
                            "captcha",
                            "o portal exigiu captcha/MFA; renove manualmente",
                        )
                        if failed is not None:
                            return failed
                        break
                    if step == "credentials":
                        write_result(
                            result_path,
                            "credentials",
                            "credenciais rejeitadas pelo portal; verifique o cofre",
                            started_at,
                        )
                        return 4
                    if step == "initial":
                        attempts["initial"] += 1
                        if attempts["initial"] > MANUAL_ATTEMPTS:
                            failed = await fail_manual_or(
                                "não foi possível avançar da tela de CPF/CNPJ",
                                "error",
                                "não foi possível avançar da tela de CPF/CNPJ",
                            )
                            if failed is not None:
                                return failed
                            break
                        stage = "preenchendo CPF/CNPJ"
                        credentials_entered = True
                        if not await _fill_initial(page, login, set_stage):
                            write_result(
                                result_path,
                                "error",
                                "campo CPF/CNPJ não encontrado ou não preenchido",
                                started_at,
                            )
                            return 5
                        stage = "aguardando a próxima tela"
                        step = await _wait_for_login_step(page, timeout=15)
                        continue
                    if step == "password":
                        attempts["password"] += 1
                        if attempts["password"] > MANUAL_ATTEMPTS:
                            failed = await fail_manual_or(
                                "não foi possível avançar da tela de senha",
                                "error",
                                "não foi possível avançar da tela de senha",
                            )
                            if failed is not None:
                                return failed
                            break
                        stage = "preenchendo CPF e senha"
                        credentials_entered = True
                        if not await _fill_password(page, user, credentials.password, set_stage):
                            write_result(
                                result_path,
                                "error",
                                "campos de CPF/senha não encontrados",
                                started_at,
                            )
                            return 5
                        step = await _wait_for_login_step(page, timeout=15)
                        continue
                    if step == "first_page_password":
                        attempts["first_page_password"] += 1
                        if attempts["first_page_password"] > MANUAL_ATTEMPTS:
                            failed = await fail_manual_or(
                                "não foi possível avançar da tela de senha",
                                "error",
                                "não foi possível avançar da tela de senha",
                            )
                            if failed is not None:
                                return failed
                            break
                        stage = "preenchendo a senha"
                        credentials_entered = True
                        if not await _fill_first_page_password(page, credentials.password):
                            write_result(
                                result_path,
                                "error",
                                "campo de senha não encontrado",
                                started_at,
                            )
                            return 5
                        step = await _wait_for_login_step(page, timeout=15)
                        continue

                    stage = "aguardando a próxima tela"
                    await page.wait_for_timeout(1000)
                    step = await _login_step(page)

                if manual_deadline is None and manual_fallback_s > 0:
                    manual_deadline = await start_manual("login automático não reconheceu a tela")

                if manual_deadline is not None:
                    stage = "aguardando a conclusão manual"
                    while time.monotonic() < manual_deadline:
                        step = await _login_step(page)
                        if step == "success":
                            return await _save_success(
                                page, context, state_path, result_path, started_at
                            )
                        await page.wait_for_timeout(1000)

                screenshot = await _capture_screenshot(
                    page,
                    result_path,
                    credentials_entered=credentials_entered,
                )
                message = "tempo esgotado aguardando o login automático"
                if manual_deadline is not None:
                    message = "tempo esgotado aguardando a conclusão manual"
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
                message = f"falha no login automático em {stage} ({exc.__class__.__name__})"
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
            f"falha no login automático ({exc.__class__.__name__})",
            started_at,
        )
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Login automático Bradesco")
    parser.add_argument("--state", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--timeout", type=int, default=120)
    return parser


if __name__ == "__main__":
    raise SystemExit(asyncio.run(auto_login(build_parser().parse_args())))
