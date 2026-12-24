from __future__ import annotations

import contextlib
import logging
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from corretor.application.logic import redact_url, redact_urls
from corretor.domain.entities import (
    AdapterFetchResult,
    AdapterManifest,
    FetchWindow,
    PluginContext,
    RawInstallment,
)
from corretor.domain.enums import PendencyKind
from corretor.domain.errors import (
    AdapterError,
    AdapterNotConfigured,
    AdapterSessionExpired,
    ValidationError,
)

from .consulta_expressa import format_query_date, parse_prestacoes_html, window_for
from .proposals import parse_proposals_html

try:
    from playwright.sync_api import Error as PlaywrightError
except ImportError:  # extras opcionais: `rpa` pode não estar instalado

    class PlaywrightError(Exception):
        """Substituto quando Playwright não está instalado."""


logger = logging.getLogger(__name__)

REFERER = (
    "https://wwwn.bradescoseguros.com.br/pnegocios/wps/myportal/portalnegocios/arealogada/auto/"
)
CONSULTA_EXPRESSA_URL = (
    "https://wwwn.bradescoseguros.com.br/pnegocios/wps/myportal/"
    "portalnegocios/arealogada/auto/servicos/consulta-expressa"
)
PORTAL_TIMEZONE = ZoneInfo("America/Sao_Paulo")

_SET_DATES_JS = """
([start, end]) => {
    const startInput = document.querySelector('input[name="filtro.dataInicial"]');
    const endInput = document.querySelector('input[name="filtro.dataFinal"]');
    if (!startInput || !endInput) {
        throw new Error('campos de data ausentes');
    }
    startInput.value = start;
    endInput.value = end;
    startInput.dispatchEvent(new Event('change', { bubbles: true }));
    endInput.dispatchEvent(new Event('change', { bubbles: true }));
}
"""

_DISMISS_PASSWORD_MODAL_JS = """
() => {
    const isVisible = (el) => {
        const rect = el.getBoundingClientRect();
        const style = window.getComputedStyle(el);
        return rect.width > 0 && rect.height > 0
            && style.visibility !== 'hidden' && style.display !== 'none';
    };
    const isLater = (el) => {
        const text = (el.value || el.textContent || '').trim().toLowerCase();
        return text === 'mais tarde';
    };
    const walk = (root) => {
        const elements = Array.from(
            root.querySelectorAll('button, a, input, [role="button"], span')
        );
        for (const el of elements) {
            if (isLater(el) && isVisible(el)) {
                return el;
            }
        }
        for (const el of root.querySelectorAll('*')) {
            if (el.shadowRoot) {
                const found = walk(el.shadowRoot);
                if (found) {
                    return found;
                }
            }
        }
        return null;
    };
    const target = walk(document);
    if (target) {
        target.click();
        return true;
    }
    return false;
}
"""

_WAIT_RESULTS_JS = """
() => {
    const hasTable = Array.from(document.querySelectorAll('th'))
        .some((th) => th.textContent.trim() === 'Cia');
    if (hasTable) {
        return true;
    }
    const text = document.body ? document.body.innerText.toLowerCase() : '';
    return [
        'não existe',
        'nao existe',
        'nenhuma presta',
        'sem presta',
        'não há presta',
        'nao ha presta',
        'não foram encontradas',
        'nao foram encontradas',
    ].some((marker) => text.includes(marker));
}
"""


class BradescoAdapter:
    manifest: AdapterManifest

    def __init__(self, manifest: AdapterManifest, context: PluginContext) -> None:
        self.manifest = manifest
        self.state_path = Path(str(context.get("bradesco_state_path", ""))).expanduser()
        self.proposals_endpoint = str(context.get("bradesco_proposals_endpoint", ""))
        self.consulta_expressa_url = str(
            context.get("bradesco_consulta_expressa_url", CONSULTA_EXPRESSA_URL)
        )
        self.collect_parcelas = bool(context.get("bradesco_collect_parcelas", True))
        self.collect_proposals = bool(context.get("bradesco_collect_proposals", False))
        self.prestacoes_days = int(context.get("bradesco_prestacoes_days", 90))
        self.prestacoes_max_pages = int(context.get("bradesco_prestacoes_max_pages", 500))
        self.headless = bool(context.get("bradesco_headless", True))
        self.timeout_ms = int(context.get("bradesco_timeout_ms", 60_000))

    def _get(self, context, url: str, accept: str):
        response = context.request.get(
            url,
            headers={"Accept": accept, "Referer": REFERER},
            timeout=self.timeout_ms,
        )
        if response.status in (401, 403) or "login" in response.url.lower():
            raise AdapterSessionExpired("sessão do Bradesco expirada; refaça o login manual")
        if not response.ok:
            raise AdapterError(f"Bradesco respondeu HTTP {response.status} em {redact_url(url)}")
        return response

    def _validate_config(self) -> None:
        if not self.collect_parcelas and not self.collect_proposals:
            raise AdapterNotConfigured(
                "coleta do Bradesco desativada: habilite parcelas ou propostas"
            )
        if self.collect_parcelas and not self.consulta_expressa_url:
            raise AdapterNotConfigured("BRADESCO_CONSULTA_EXPRESSA_URL não configurada")
        if self.collect_proposals and not self.proposals_endpoint:
            raise AdapterNotConfigured("BRADESCO_PROPOSALS_ENDPOINT não configurado")
        if not self.state_path.exists():
            raise AdapterSessionExpired(
                "sessão do Bradesco não encontrada em "
                f"{self.state_path}. Faça o login para gerar o state.json."
            )

    def _reference_date(self) -> date:
        return datetime.now(PORTAL_TIMEZONE).date()

    def _collect_sources(self, context) -> AdapterFetchResult:
        items: list[RawInstallment] = []
        completed: set[PendencyKind] = set()
        windows: dict[PendencyKind, FetchWindow] = {}
        errors: list[str] = []

        if self.collect_parcelas:
            window = window_for(self._reference_date(), self.prestacoes_days)
            try:
                items.extend(self._collect_consulta_expressa(context, window))
            except (AdapterSessionExpired, ValidationError):
                raise
            except AdapterError as exc:
                errors.append(f"prestações pendentes: {exc}")
            else:
                completed.add(PendencyKind.PARCELA)
                windows[PendencyKind.PARCELA] = window

        if self.collect_proposals:
            try:
                proposals = self._get(context, self.proposals_endpoint, "text/html")
                items.extend(parse_proposals_html(proposals.text()))
            except (AdapterSessionExpired, ValidationError):
                raise
            except AdapterError as exc:
                errors.append(f"propostas pendentes: {exc}")
            else:
                completed.add(PendencyKind.PROPOSTA)

        if not completed:
            raise AdapterError("; ".join(errors) or "nenhuma fonte do Bradesco concluiu")

        return AdapterFetchResult(
            items=tuple(items),
            completed_kinds=frozenset(completed),
            completed_windows=windows,
            errors=tuple(errors),
        )

    def _is_login_page(self, page) -> bool:
        try:
            path = urlsplit(page.url).path.lower()
        except (PlaywrightError, ValueError) as exc:
            logger.debug("não foi possível ler a URL da página: %s", exc)
            path = ""
        if any(token in path for token in ("/nidp/", "/plogin", "/login")):
            return True
        try:
            title = page.title().lower()
        except PlaywrightError as exc:
            logger.debug("não foi possível ler o título da página: %s", exc)
            title = ""
        if "access gateway" in title:
            return True
        try:
            text = page.inner_text("body").lower()
        except PlaywrightError as exc:
            logger.debug("não foi possível ler o texto da página: %s", exc)
            text = ""
        return "entre com seus dados" in text

    def _frame_is_login(self, frame) -> bool:
        try:
            path = urlsplit(frame.url).path.lower()
            if any(token in path for token in ("/nidp/", "/plogin", "/login")):
                return True
            content = frame.content().lower()
        except (PlaywrightError, ValueError):
            return False
        return "access gateway" in content or "entre com seus dados" in content

    def _password_modal_visible(self, target) -> bool:
        try:
            modal = target.get_by_text(re.compile("sua senha expira em breve", re.IGNORECASE))
            return modal.count() > 0 and modal.first.is_visible()
        except PlaywrightError:
            return False

    def _dismiss_password_modal(self, target) -> bool:
        if not self._password_modal_visible(target):
            return False
        for pattern in (
            re.compile("mais tarde", re.IGNORECASE),
            re.compile("fechar", re.IGNORECASE),
            re.compile("close", re.IGNORECASE),
        ):
            try:
                button = target.get_by_role("button", name=pattern)
                if button.count() and button.first.is_visible():
                    button.first.click(timeout=5_000)
                    return True
            except PlaywrightError:
                continue
        try:
            link = target.get_by_text(re.compile("mais tarde", re.IGNORECASE))
            if link.count() and link.first.is_visible():
                link.first.click(timeout=5_000)
                return True
        except PlaywrightError:
            pass
        return False

    def _dismiss_password_modal_js(self, target) -> bool:
        try:
            return bool(target.evaluate(_DISMISS_PASSWORD_MODAL_JS))
        except PlaywrightError:
            return False

    def _dismiss_password_modal_all(self, context) -> bool:
        dismissed = False
        try:
            pages = list(context.pages)
        except PlaywrightError as exc:
            logger.debug("não foi possível listar páginas do contexto: %s", exc)
            pages = []
        for page in pages:
            targets = [page]
            with contextlib.suppress(PlaywrightError):
                targets.extend(page.frames)
            for target in targets:
                if target is None:
                    continue
                if self._dismiss_password_modal_js(target):
                    dismissed = True
                if self._dismiss_password_modal(target):
                    dismissed = True
        if dismissed:
            logger.info("modal de expiração de senha do Bradesco fechado em 'Mais tarde'")
        return dismissed

    def _click_with_modal_retry(self, locator, context, *pages) -> None:
        self._dismiss_password_modal_all(context)
        try:
            locator.click(timeout=min(self.timeout_ms, 10_000))
            return
        except PlaywrightError as exc:
            if not self._dismiss_password_modal_all(context):
                raise
            for page in pages:
                if page is not None:
                    with contextlib.suppress(PlaywrightError):
                        page.wait_for_timeout(500)
                    break
            try:
                locator.click(timeout=self.timeout_ms)
            except PlaywrightError:
                raise exc from None

    def _next_page_locator(self, target):
        pattern = re.compile(r"pr[óo]xima\s+p[áa]gina", re.IGNORECASE)
        locator = target.get_by_role("button", name=pattern)
        if locator.count():
            return locator
        locator = target.get_by_role("link", name=pattern)
        if locator.count():
            return locator
        return target.get_by_text(pattern)

    def _raise_session_or_error(self, page, message: str, exc: Exception | None) -> None:
        if self._is_login_page(page):
            raise AdapterSessionExpired(
                "sessão do Bradesco expirada; refaça o login manual"
            ) from exc
        error = AdapterError(message)
        if exc is not None:
            raise error from exc
        raise error

    def _ensure_outras_consultas_tab(self, frame) -> None:
        select = frame.locator("#id-tipo-consulta")
        if select.is_visible():
            return
        tab = frame.locator("#id-img-aba-outros")
        try:
            tab.click(timeout=self.timeout_ms)
            select.wait_for(state="visible", timeout=self.timeout_ms)
        except PlaywrightError as exc:
            raise AdapterError("aba 'Outras Consultas' não abriu na Consulta Expressa") from exc

    def _wait_for_results(self, frame) -> None:
        try:
            frame.wait_for_function(_WAIT_RESULTS_JS, timeout=self.timeout_ms)
        except PlaywrightError as exc:
            if self._frame_is_login(frame):
                raise AdapterSessionExpired(
                    "sessão do Bradesco expirada; refaça o login manual"
                ) from exc
            raise AdapterError("resultado de prestações pendentes não carregou") from exc

    def _wait_for_change(self, frame, previous_url: str) -> None:
        with contextlib.suppress(PlaywrightError):
            frame.wait_for_function(
                "previous => location.href !== previous",
                arg=previous_url,
                timeout=self.timeout_ms,
            )
        self._wait_for_results(frame)

    def _collect_consulta_expressa(
        self,
        context,
        window: FetchWindow,
    ) -> list[RawInstallment]:
        page = context.new_page()
        try:
            page.goto(
                self.consulta_expressa_url,
                wait_until="domcontentloaded",
                timeout=self.timeout_ms,
            )
            if self._is_login_page(page):
                raise AdapterSessionExpired("sessão do Bradesco expirada; refaça o login manual")
            self._dismiss_password_modal_all(context)

            try:
                page.wait_for_selector(
                    "iframe[name='bspn-iframe-submit-dp']",
                    state="attached",
                    timeout=self.timeout_ms,
                )
            except PlaywrightError as exc:
                self._raise_session_or_error(
                    page,
                    "iframe da Consulta Expressa não encontrado",
                    exc,
                )

            frame = page.frame(name="bspn-iframe-submit-dp")
            if frame is None:
                self._raise_session_or_error(
                    page,
                    "iframe da Consulta Expressa não disponível",
                    None,
                )
            if self._frame_is_login(frame):
                raise AdapterSessionExpired("sessão do Bradesco expirada; refaça o login manual")

            try:
                frame.wait_for_selector(
                    "#id-tipo-consulta",
                    state="attached",
                    timeout=self.timeout_ms,
                )
            except PlaywrightError as exc:
                if self._frame_is_login(frame):
                    raise AdapterSessionExpired(
                        "sessão do Bradesco expirada; refaça o login manual"
                    ) from exc
                self._raise_session_or_error(
                    page,
                    "menu da Consulta Expressa não carregou",
                    exc,
                )

            self._dismiss_password_modal_all(context)
            self._ensure_outras_consultas_tab(frame)
            self._dismiss_password_modal_all(context)
            filter_ready = False
            last_error: Exception | None = None
            for attempt in range(3):
                self._dismiss_password_modal_all(context)
                try:
                    frame.select_option("#id-tipo-consulta", "6")
                except PlaywrightError as exc:
                    last_error = exc
                try:
                    frame.wait_for_selector(
                        "input[value='Consultar em tela']",
                        timeout=min(self.timeout_ms, 20_000),
                    )
                    frame.wait_for_function(
                        "() => typeof submeterOutrasConsultas === 'function'",
                        timeout=min(self.timeout_ms, 20_000),
                    )
                    filter_ready = True
                    break
                except PlaywrightError as exc:
                    last_error = exc
                    if self._frame_is_login(frame):
                        raise AdapterSessionExpired(
                            "sessão do Bradesco expirada; refaça o login manual"
                        ) from exc
                    if attempt < 2:
                        logger.warning(
                            "filtro de prestações pendentes não carregou; "
                            "tentando novamente (%s/3)",
                            attempt + 1,
                        )
                        self._ensure_outras_consultas_tab(frame)
                        frame.wait_for_timeout(1000)
            if not filter_ready:
                raise AdapterError("filtro de prestações pendentes não carregou") from last_error

            try:
                frame.evaluate(
                    _SET_DATES_JS,
                    [format_query_date(window.start), format_query_date(window.end)],
                )
                frame.select_option("select[name='corretorSucursal']", "TODOS")
            except PlaywrightError as exc:
                raise AdapterError(
                    "não foi possível preencher o filtro de prestações pendentes"
                ) from exc

            self._dismiss_password_modal_all(context)
            previous_url = frame.url
            existing_page_ids = {id(item) for item in context.pages}
            click_error: Exception | None = None
            result_page = frame
            try:
                with context.expect_page(timeout=min(self.timeout_ms, 15_000)) as page_info:
                    self._click_with_modal_retry(
                        frame.locator("input[value='Consultar em tela']"),
                        context,
                        page,
                    )
                result_page = page_info.value
                result_page.wait_for_load_state("domcontentloaded", timeout=self.timeout_ms)
            except PlaywrightError as exc:
                click_error = exc
                new_pages = [item for item in context.pages if id(item) not in existing_page_ids]
                if new_pages:
                    result_page = new_pages[-1]
                    result_page.wait_for_load_state("domcontentloaded", timeout=self.timeout_ms)
            self._dismiss_password_modal_all(context)
            try:
                if result_page is frame:
                    self._wait_for_change(result_page, previous_url)
                else:
                    self._wait_for_results(result_page)
            except PlaywrightError as exc:
                if click_error is not None:
                    raise AdapterError(
                        "não foi possível consultar as prestações pendentes"
                    ) from exc
                raise

            try:
                items = parse_prestacoes_html(result_page.content())
                pages = 1
                while True:
                    next_button = self._next_page_locator(result_page)
                    if next_button.count() == 0 or not next_button.first.is_visible():
                        break
                    pages += 1
                    if pages > self.prestacoes_max_pages:
                        raise AdapterError("limite de páginas de prestações pendentes excedido")
                    previous_url = result_page.url
                    self._click_with_modal_retry(next_button.first, context, result_page, page)
                    self._wait_for_change(result_page, previous_url)
                    items.extend(parse_prestacoes_html(result_page.content()))
            finally:
                if result_page is not page and result_page is not frame:
                    with contextlib.suppress(PlaywrightError):
                        result_page.close()

            seen: set[tuple[str, int, date]] = set()
            for item in items:
                key = (item.policy_number, item.installment_number, item.due_date)
                if key in seen:
                    raise AdapterError("registro duplicado entre páginas de prestações pendentes")
                seen.add(key)
            return items
        finally:
            with contextlib.suppress(PlaywrightError):
                page.close()

    def fetch_pending_report(self) -> AdapterFetchResult:
        self._validate_config()

        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise AdapterNotConfigured(
                "Playwright não instalado. Instale o extra 'rpa': uv pip install -e '.[rpa]'"
            ) from exc

        try:
            with sync_playwright() as playwright:
                try:
                    browser = playwright.chromium.launch(headless=self.headless, channel="chrome")
                except PlaywrightError:  # Chrome do sistema ausente; usa Chromium empacotado
                    browser = playwright.chromium.launch(headless=self.headless)

                context = browser.new_context(
                    locale="pt-BR",
                    timezone_id="America/Sao_Paulo",
                    storage_state=str(self.state_path),
                    viewport={"width": 1440, "height": 900},
                )
                try:
                    return self._collect_sources(context)
                finally:
                    context.close()
                    browser.close()
        except (AdapterSessionExpired, AdapterError, ValidationError):
            raise
        except Exception as exc:  # noqa: BLE001 - falha inesperada vira AdapterError redigido
            logger.exception("falha ao consultar o Bradesco")
            detail = redact_urls(" ".join(str(exc).split()))
            message = f"falha ao consultar o Bradesco: {exc.__class__.__name__}"
            if detail:
                message = f"{message}: {detail}"
            raise AdapterError(message) from exc

    def fetch_pending(self) -> list[RawInstallment]:
        result = self.fetch_pending_report()
        if result.errors:
            raise AdapterError("coleta parcial: " + "; ".join(result.errors))
        return list(result.items)


__all__ = ["BradescoAdapter"]
