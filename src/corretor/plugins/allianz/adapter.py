from __future__ import annotations

import contextlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from corretor.application.logic import redact_urls
from corretor.domain.entities import (
    AdapterFetchResult,
    AdapterManifest,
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

from .csv_export import parse_brl_cents, parse_export

try:
    from playwright.sync_api import Error as PlaywrightError
except ImportError:  # extras opcionais: `rpa` pode não estar instalado

    class PlaywrightError(Exception):
        """Substituto quando Playwright não está instalado."""


logger = logging.getLogger(__name__)

DEFAULT_LEGACY_URL = "https://www.allianznet.com.br/drbl13/avencer/control.do"
DEFAULT_EXPORT_URL = "https://www.allianznet.com.br/drbl13/GerarArquivoServlet"

TOTALS_HEADERS = ("Ramo", "Ramo BR", "Qtd.Apólices", "Qtd.Pcs.", "Prêmio")


@dataclass(frozen=True, slots=True)
class TotalsRow:
    label: str
    ramo: str
    ramo_br: str
    qtd_apolices: int
    qtd_parcelas: int
    premio_cents: int


def totals_row_from_cells(headers: Sequence[str], cells: Sequence[str]) -> TotalsRow:
    """Mapeia uma linha da visão de totais pelos nomes dos cabeçalhos."""
    index = {header.strip(): position for position, header in enumerate(headers)}
    missing = [name for name in TOTALS_HEADERS if name not in index]
    if missing:
        raise AdapterError("colunas ausentes na visão de totais da Allianz: " + ", ".join(missing))

    def cell(name: str) -> str:
        position = index.get(name)
        if position is None or position >= len(cells):
            raise AdapterError(f"coluna {name!r} ausente na visão de totais da Allianz")
        return cells[position].strip()

    label = cell("Ramo")
    ramo = label.split(" - ", 1)[0].strip()
    if not ramo.isdigit():
        raise AdapterError("ramo inválido na visão de totais da Allianz")
    ramo_br = cell("Ramo BR")
    if not ramo_br:
        raise AdapterError("Ramo BR vazio na visão de totais da Allianz")

    return TotalsRow(
        label=label,
        ramo=ramo,
        ramo_br=ramo_br,
        qtd_apolices=_parse_screen_int(cell("Qtd.Apólices"), "Qtd.Apólices"),
        qtd_parcelas=_parse_screen_int(cell("Qtd.Pcs."), "Qtd.Pcs."),
        premio_cents=parse_brl_cents(cell("Prêmio")),
    )


class AllianzAdapter:
    manifest: AdapterManifest

    def __init__(self, manifest: AdapterManifest, context: PluginContext) -> None:
        self.manifest = manifest
        self.state_path = Path(str(context.get("allianz_state_path", ""))).expanduser()
        self.legacy_url = str(context.get("allianz_legacy_url", DEFAULT_LEGACY_URL))
        self.export_url = str(context.get("allianz_export_url", DEFAULT_EXPORT_URL))
        self.headless = bool(context.get("allianz_headless", False))
        self.timeout_ms = int(context.get("allianz_timeout_ms", 60_000))
        self.max_pages = int(context.get("allianz_max_pages", 50))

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
            logger.exception("falha ao consultar a Allianz")
            detail = redact_urls(" ".join(str(exc).split()))
            message = f"falha ao consultar a Allianz: {exc.__class__.__name__}"
            if detail:
                message = f"{message}: {detail}"
            raise AdapterError(message) from exc

    def fetch_pending(self) -> list[RawInstallment]:
        result = self.fetch_pending_report()
        if result.errors:
            raise AdapterError("coleta parcial: " + "; ".join(result.errors))
        return list(result.items)

    def _validate_config(self) -> None:
        if not self.legacy_url.strip() or not self.export_url.strip():
            raise AdapterNotConfigured("URL da tela/exportação da Allianz não configurada")
        if not self.state_path.exists():
            raise AdapterSessionExpired(
                "sessão da Allianz não encontrada em "
                f"{self.state_path}. Faça o login para gerar o state.json."
            )

    def _collect_sources(self, context) -> AdapterFetchResult:
        page = context.new_page()
        try:
            totals = self._load_totals(page)
            if not totals:
                return AdapterFetchResult(
                    items=(),
                    completed_kinds=frozenset({PendencyKind.PARCELA}),
                )

            susep, corretor = self._filter_identity(page)
            items: list[RawInstallment] = []
            for row in totals:
                try:
                    text = self._fetch_export(context, susep, corretor, row)
                    parsed = parse_export(text, ramo_label=row.label)
                    self._validate_totals(row, parsed)
                except AdapterSessionExpired:
                    raise
                except (AdapterError, ValidationError) as exc:
                    raise AdapterError(f"ramo {row.label}: {exc}") from exc
                items.extend(parsed)

            logger.info(
                "Allianz: %s ramo(s) e %s parcela(s) coletadas",
                len(totals),
                len(items),
            )
            return AdapterFetchResult(
                items=tuple(items),
                completed_kinds=frozenset({PendencyKind.PARCELA}),
            )
        finally:
            with contextlib.suppress(PlaywrightError):
                page.close()

    def _load_totals(self, page) -> list[TotalsRow]:
        try:
            page.goto(
                self.legacy_url,
                wait_until="domcontentloaded",
                timeout=self.timeout_ms,
            )
        except PlaywrightError as exc:
            if self._is_login_page(page):
                raise self._session_expired_error(page) from exc
            raise AdapterError("não foi possível abrir a tela da Allianz") from exc

        self._ensure_not_login(page)
        try:
            page.wait_for_selector(
                "table#tableResult",
                state="attached",
                timeout=self.timeout_ms,
            )
        except PlaywrightError as exc:
            if self._is_login_page(page):
                raise self._session_expired_error(page) from exc
            raise AdapterError("tela de Parcelas Inadimplentes não carregou") from exc

        headers = self._table_headers(page)
        if headers and headers[0].startswith("Recibo"):
            back = page.locator("#cmdVoltar").first
            if back.count() == 0:
                raise AdapterError("botão Voltar da tela de parcelas não encontrado")
            try:
                with page.expect_navigation(
                    wait_until="domcontentloaded",
                    timeout=self.timeout_ms,
                ):
                    back.click()
                page.wait_for_selector(
                    "table#tableResult",
                    state="attached",
                    timeout=self.timeout_ms,
                )
            except PlaywrightError as exc:
                if self._is_login_page(page):
                    raise self._session_expired_error(page) from exc
                raise AdapterError("não foi possível voltar para a visão de totais") from exc
            headers = self._table_headers(page)

        if not headers or headers[0] != "Cd.Corretor":
            raise AdapterError("visão de totais da Allianz não encontrada")

        rows: list[TotalsRow] = []
        pages = 0
        while True:
            rows.extend(self._parse_totals_page(page))
            pages += 1
            if pages > self.max_pages:
                raise AdapterError("limite de páginas da visão de totais da Allianz excedido")

            next_button = page.locator("#cmdPosterior").first
            if next_button.count() == 0:
                break
            try:
                if not next_button.is_visible() or not next_button.is_enabled():
                    break
            except PlaywrightError:
                break
            try:
                with page.expect_navigation(
                    wait_until="domcontentloaded",
                    timeout=self.timeout_ms,
                ):
                    next_button.click()
                page.wait_for_selector(
                    "table#tableResult",
                    state="attached",
                    timeout=self.timeout_ms,
                )
            except PlaywrightError as exc:
                if self._is_login_page(page):
                    raise self._session_expired_error(page) from exc
                raise AdapterError(
                    "não foi possível avançar na visão de totais da Allianz"
                ) from exc

            headers = self._table_headers(page)
            if not headers or headers[0] != "Cd.Corretor":
                raise AdapterError("visão de totais da Allianz mudou durante a paginação")

        seen: set[tuple[str, str]] = set()
        unique: list[TotalsRow] = []
        for row in rows:
            key = (row.ramo, row.ramo_br)
            if key in seen:
                raise AdapterError("ramo duplicado na visão de totais da Allianz")
            seen.add(key)
            unique.append(row)
        return unique

    def _parse_totals_page(self, page) -> list[TotalsRow]:
        headers = self._table_headers(page)
        rows = page.locator("table#tableResult tr").all()
        parsed: list[TotalsRow] = []
        for row in rows[1:]:
            cells = [cell.inner_text().strip() for cell in row.locator("td").all()]
            if not cells:
                continue
            if len(cells) != len(headers):
                raise AdapterError("linha de totais da Allianz com quantidade de colunas diferente")
            parsed.append(totals_row_from_cells(headers, cells))
        return parsed

    def _table_headers(self, page) -> list[str]:
        return [value.strip() for value in page.locator("table#tableResult th").all_inner_texts()]

    def _filter_identity(self, page) -> tuple[str, str]:
        susep = page.locator("#formFiltro input[name='susep']").first.input_value().strip()
        corretor = page.locator("#formFiltro input[name='codCorretor']").first.input_value().strip()
        if not susep or not corretor:
            raise AdapterError("códigos do corretor não encontrados na tela da Allianz")
        return susep, corretor

    def _fetch_export(
        self,
        context,
        susep: str,
        corretor: str,
        row: TotalsRow,
    ) -> str:
        query = urlencode(
            {
                "opcao": "S2",
                "susep": susep,
                "corretor": corretor,
                "vctoIni": "",
                "vctoFim": "",
                "ramo": row.ramo,
                "ramoBR": row.ramo_br,
                "tipo": "INA",
                "company": "BRA",
            }
        )
        url = f"{self.export_url}?{query}"
        response = context.request.get(
            url,
            headers={
                "Referer": self.legacy_url,
                "Accept": "application/vnd.ms-excel,text/csv,*/*",
            },
            timeout=self.timeout_ms,
        )
        if response.status in (401, 403):
            raise AdapterSessionExpired("sessão da Allianz expirada; refaça o login manual")
        if "login" in response.url.lower():
            raise AdapterSessionExpired("sessão da Allianz expirada; refaça o login manual")
        if response.status != 200:
            raise AdapterError(f"exportação do ramo {row.label} falhou: HTTP {response.status}")

        content_type = (response.headers.get("content-type") or "").lower()
        body = response.body()
        if not body:
            raise AdapterError(f"exportação do ramo {row.label} veio vazia")
        if "html" in content_type:
            latin = body.decode("latin-1", errors="replace").lower()
            utf8 = body.decode("utf-8", errors="replace").lower()
            text = latin if latin == utf8 else f"{latin}\n{utf8}"
            if (
                "error.checksum.validation" in text
                or "erro de validação de dados" in text
                or "erro de validacao de dados" in text
            ):
                raise AdapterSessionExpired(
                    "sessão legada da Allianz inválida; renove a conexão abrindo "
                    "Gestão → Financeiro → Gestão de Parcelas no portal"
                )
            if (
                "entre com seus dados" in text
                or "access gateway" in text
                or "gestão de erros" in text
                or "gestao de erros" in text
            ):
                raise AdapterSessionExpired("sessão da Allianz expirada; refaça o login manual")
            raise AdapterError(f"exportação do ramo {row.label} retornou HTML em vez de CSV")
        if "excel" not in content_type and "csv" not in content_type:
            raise AdapterError(
                f"exportação do ramo {row.label} retornou {content_type or 'sem content-type'}"
            )

        try:
            return body.decode("utf-8-sig")
        except UnicodeDecodeError:
            return body.decode("latin-1")

    def _validate_totals(self, row: TotalsRow, items: list[RawInstallment]) -> None:
        if any(not item.policy_number.startswith(f"{row.ramo}-") for item in items):
            raise AdapterError(f"ramo do CSV não confere com a visão de totais: {row.label}")
        if len(items) != row.qtd_parcelas:
            raise AdapterError(
                "quantidade de parcelas não confere na Allianz: "
                f"tela={row.qtd_parcelas}, csv={len(items)}"
            )
        total_cents = sum(item.amount_cents for item in items)
        if total_cents != row.premio_cents:
            raise AdapterError(
                "soma dos prêmios não confere na Allianz: "
                f"tela={row.premio_cents}, csv={total_cents}"
            )

    def _is_checksum_error(self, page) -> bool:
        try:
            url = page.url.lower()
        except PlaywrightError as exc:
            logger.debug("página fechando ao checar erro de checksum: %s", exc)
            url = ""
        if "errservlet.jsp" in url and "checksum" in url:
            return True

        try:
            title = page.title().lower()
        except PlaywrightError as exc:
            logger.debug("não foi possível ler o título ao checar checksum: %s", exc)
            title = ""
        if "gestão de erros" not in title and "gestao de erros" not in title:
            return False

        try:
            text = page.locator("body").inner_text(timeout=2_000).lower()
        except PlaywrightError:
            return False
        return (
            "erro de validação de dados" in text
            or "erro de validacao de dados" in text
            or "checksum" in text
        )

    def _session_expired_error(self, page) -> AdapterSessionExpired:
        if self._is_checksum_error(page):
            return AdapterSessionExpired(
                "sessão legada da Allianz inválida; renove a conexão abrindo "
                "Gestão → Financeiro → Gestão de Parcelas no portal"
            )
        return AdapterSessionExpired("sessão da Allianz expirada; refaça o login manual")

    def _ensure_not_login(self, page) -> None:
        if self._is_login_page(page):
            raise self._session_expired_error(page)

    def _is_login_page(self, page) -> bool:
        try:
            path = urlsplit(page.url).path.lower()
        except (PlaywrightError, ValueError) as exc:
            logger.debug("não foi possível ler a URL da página da Allianz: %s", exc)
            path = ""
        if any(token in path for token in ("/login", "/nidp/", "/plogin", "/idp/")):
            return True
        try:
            title = page.title().lower()
        except PlaywrightError as exc:
            logger.debug("não foi possível ler o título da página da Allianz: %s", exc)
            title = ""
        if (
            "access gateway" in title
            or "gestão de erros" in title
            or "gestao de erros" in title
            or "login" in title
        ):
            return True
        try:
            text = page.locator("body").inner_text(timeout=2_000).lower()
        except PlaywrightError as exc:
            logger.debug("não foi possível ler o texto da página da Allianz: %s", exc)
            text = ""
        return (
            "entre com seus dados" in text
            or "access gateway" in text
            or "identification" in text
            or "password" in text
        )


def _parse_screen_int(value: str, field: str) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise AdapterError(f"{field} inválido na visão de totais da Allianz") from exc
    if number < 0:
        raise AdapterError(f"{field} negativo na visão de totais da Allianz")
    return number


__all__ = [
    "AllianzAdapter",
    "TotalsRow",
    "totals_row_from_cells",
]
