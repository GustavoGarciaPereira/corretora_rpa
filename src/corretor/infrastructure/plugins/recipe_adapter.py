from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from corretor.application.logic import Recipe, SourceSpec, redact_urls
from corretor.domain.entities import (
    AdapterFetchResult,
    AdapterManifest,
    PluginContext,
    RawInstallment,
)
from corretor.domain.errors import (
    AdapterError,
    AdapterNotConfigured,
    AdapterSessionExpired,
    ValidationError,
)
from corretor.infrastructure.config import BASE_DIR

from .recipe import extract_recipe_items

logger = logging.getLogger(__name__)


class RecipeAdapter:
    """Adapter genérico guiado por `recipe.yaml` (sem código por seguradora)."""

    manifest: AdapterManifest

    def __init__(
        self,
        manifest: AdapterManifest,
        recipe: Recipe,
        context: PluginContext | None = None,
        *,
        html_loader: Callable[[], str] | None = None,
    ) -> None:
        self.manifest = manifest
        self.recipe = recipe
        self.context = context or PluginContext()
        self._html_loader = html_loader

    def _source(self) -> SourceSpec:
        if self.recipe.source is None:
            raise AdapterNotConfigured("receita sem fonte (source) configurada")
        return self.recipe.source

    def _url(self, source: SourceSpec) -> str:
        url = ""
        if source.url_config:
            url = str(self.context.get(source.url_config) or "").strip()
        return url or source.url.strip()

    def _state_path(self, source: SourceSpec) -> Path | None:
        if not self.manifest.requires_session:
            return None
        configured = ""
        if source.state_path_config:
            configured = str(self.context.get(source.state_path_config) or "")
        if not configured and self.manifest.session is not None:
            configured = self.manifest.session.state_path
        if not configured:
            return None
        path = Path(configured).expanduser()
        if not path.is_absolute():
            path = BASE_DIR / path
        return path

    def _headless(self, source: SourceSpec) -> bool:
        if source.headless_config:
            raw = self.context.get(source.headless_config, source.headless)
            if isinstance(raw, bool):
                return raw
            return str(raw).strip().lower() in {"1", "true", "yes", "on"}
        return source.headless

    def _is_session_expired(self, page, source: SourceSpec) -> bool:
        url = str(page.url).lower()
        if any(token.lower() in url for token in source.login_url_contains):
            return True
        for selector in source.session_expired_selectors:
            if page.locator(selector).count() > 0:
                return True
        return False

    def _read_html(self) -> str:
        if self._html_loader is not None:
            return self._html_loader()
        source = self._source()
        url = self._url(source)
        if not url:
            raise AdapterNotConfigured("URL da receita não configurada")
        state_path = self._state_path(source)
        if self.manifest.requires_session:
            if state_path is None:
                raise AdapterNotConfigured("sessão da receita não configurada")
            if not state_path.exists():
                raise AdapterSessionExpired(
                    f"sessão não encontrada em {state_path}. Faça o login para gerar o state.json."
                )
        try:
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise AdapterNotConfigured(
                "Playwright não instalado. Instale o extra 'rpa': uv pip install -e '.[rpa]'"
            ) from exc

        try:
            with sync_playwright() as playwright:
                try:
                    browser = playwright.chromium.launch(
                        headless=self._headless(source), channel="chrome"
                    )
                except PlaywrightError:
                    browser = playwright.chromium.launch(headless=self._headless(source))
                context_kwargs: dict[str, object] = {
                    "locale": "pt-BR",
                    "timezone_id": "America/Sao_Paulo",
                    "viewport": {"width": 1440, "height": 900},
                }
                if state_path is not None and state_path.exists():
                    context_kwargs["storage_state"] = str(state_path)
                context = browser.new_context(**context_kwargs)
                try:
                    page = context.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=source.timeout_ms)
                    if self._is_session_expired(page, source):
                        raise AdapterSessionExpired("sessão da receita expirada; renove a conexão")
                    if source.wait_for:
                        try:
                            page.wait_for_selector(
                                ", ".join(source.wait_for),
                                state="attached",
                                timeout=source.timeout_ms,
                            )
                        except PlaywrightError as exc:
                            if self._is_session_expired(page, source):
                                raise AdapterSessionExpired(
                                    "sessão da receita expirada; renove a conexão"
                                ) from exc
                            raise AdapterError("conteúdo da receita não carregou") from exc
                    if self._is_session_expired(page, source):
                        raise AdapterSessionExpired("sessão da receita expirada; renove a conexão")
                    return page.content()
                finally:
                    context.close()
                    browser.close()
        except (AdapterError, ValidationError):
            raise
        except Exception as exc:  # noqa: BLE001 - falha inesperada vira AdapterError redigido
            logger.exception("falha ao carregar HTML da receita %s", self.manifest.slug)
            detail = redact_urls(" ".join(str(exc).split()))
            message = f"falha ao carregar a receita {self.manifest.slug}: {exc.__class__.__name__}"
            if detail:
                message = f"{message}: {detail}"
            raise AdapterError(message) from exc

    def fetch_pending_report(self) -> AdapterFetchResult:
        html = self._read_html()
        items = extract_recipe_items(self.recipe, html)
        return AdapterFetchResult(
            items=tuple(items),
            completed_kinds=frozenset({self.recipe.kind}),
        )

    def fetch_pending(self) -> list[RawInstallment]:
        result = self.fetch_pending_report()
        if result.errors:
            raise AdapterError("coleta parcial: " + "; ".join(result.errors))
        return list(result.items)


__all__ = ["RecipeAdapter"]
