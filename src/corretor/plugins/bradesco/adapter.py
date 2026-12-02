from __future__ import annotations

import logging
from pathlib import Path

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
)

from .mapping import map_payload
from .proposals import parse_proposals_html

logger = logging.getLogger(__name__)

REFERER = (
    "https://wwwn.bradescoseguros.com.br/pnegocios/wps/myportal/portalnegocios/arealogada/auto/"
)


class BradescoAdapter:
    manifest: AdapterManifest

    def __init__(self, manifest: AdapterManifest, context: PluginContext) -> None:
        self.manifest = manifest
        self.state_path = Path(str(context.get("bradesco_state_path", ""))).expanduser()
        self.endpoint = str(context.get("bradesco_endpoint", ""))
        self.proposals_endpoint = str(context.get("bradesco_proposals_endpoint", ""))
        self.collect_parcelas = bool(context.get("bradesco_collect_parcelas", False))
        self.collect_proposals = bool(context.get("bradesco_collect_proposals", True))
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
            raise AdapterError(f"Bradesco respondeu HTTP {response.status} em {url}")
        return response

    def _validate_config(self) -> None:
        if not self.collect_parcelas and not self.collect_proposals:
            raise AdapterNotConfigured(
                "coleta do Bradesco desativada: habilite parcelas ou propostas"
            )
        if self.collect_parcelas and not self.endpoint:
            raise AdapterNotConfigured("BRADESCO_ENDPOINT não configurado")
        if self.collect_proposals and not self.proposals_endpoint:
            raise AdapterNotConfigured("BRADESCO_PROPOSALS_ENDPOINT não configurado")
        if not self.state_path.exists():
            raise AdapterSessionExpired(
                "sessão do Bradesco não encontrada em "
                f"{self.state_path}. Faça o login para gerar o state.json."
            )

    def _collect_sources(self, context) -> AdapterFetchResult:
        items: list[RawInstallment] = []
        completed: set[PendencyKind] = set()
        errors: list[str] = []

        if self.collect_parcelas:
            try:
                response = self._get(context, self.endpoint, "application/json")
                items.extend(map_payload(response.json()))
            except AdapterSessionExpired:
                raise
            except AdapterError as exc:
                errors.append(f"parcelas em atraso: {exc}")
            else:
                completed.add(PendencyKind.PARCELA)

        if self.collect_proposals:
            try:
                proposals = self._get(context, self.proposals_endpoint, "text/html")
                items.extend(parse_proposals_html(proposals.text()))
            except AdapterSessionExpired:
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
            errors=tuple(errors),
        )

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
                except Exception:  # noqa: BLE001 - fallback para Chromium do Playwright
                    browser = playwright.chromium.launch(headless=self.headless)

                context = browser.new_context(
                    locale="pt-BR",
                    timezone_id="America/Sao_Paulo",
                    storage_state=str(self.state_path),
                )
                try:
                    return self._collect_sources(context)
                finally:
                    context.close()
                    browser.close()
        except AdapterSessionExpired:
            raise
        except AdapterError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("falha ao consultar o Bradesco")
            detail = " ".join(str(exc).split())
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
