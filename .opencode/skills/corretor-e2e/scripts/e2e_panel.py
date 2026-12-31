"""Roteiro E2E do painel do Corretor RPA (use banco temporário).

Uso:
    PANEL_URL=http://127.0.0.1:6061 E2E_ALLOW_WRITES=1 \
      uv run python .opencode/skills/corretor-e2e/scripts/e2e_panel.py

Nunca aponte para o banco real: o roteiro altera status e cria eventos.
O Chrome do sistema é usado porque o Chromium bundled pode não estar instalado.
"""

from __future__ import annotations

import csv
import io
import os
import time
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("PANEL_URL", "http://127.0.0.1:6061").rstrip("/")
ALLOW_WRITES = os.environ.get("E2E_ALLOW_WRITES") == "1"
HEADLESS = os.environ.get("E2E_HEADLESS") == "1"
AUTH_USERNAME = os.environ.get("E2E_AUTH_USERNAME", "")
AUTH_PASSWORD = os.environ.get("E2E_AUTH_PASSWORD", "")
ROWS = "tr[id^='pendency-']"


def step(name: str) -> None:
    print(f"[e2e] {name}", flush=True)


def count_rows(page) -> int:
    return page.locator(ROWS).count()


def export_count(page, path: str, params: dict[str, str]) -> int:
    """Conta linhas esperadas pela exportação CSV (evita contagens fixas de seed)."""
    response = page.request.get(f"{BASE}{path}?{urlencode(params)}")
    if response.status != 200:
        raise SystemExit(f"falha ao consultar {path}: HTTP {response.status}")
    text = response.text().lstrip("\ufeff")
    table = list(csv.reader(io.StringIO(text), delimiter=";"))
    return max(0, len(table) - 1)


def launch_browser(playwright):
    """Usa o Chrome do sistema e cai no Chromium empacotado se ele faltar."""
    try:
        return playwright.chromium.launch(headless=HEADLESS, channel="chrome")
    except Exception:  # noqa: BLE001 - CI pode ter só o Chromium do Playwright
        return playwright.chromium.launch(headless=HEADLESS)


def wait_collection_finished(page, timeout_s: float = 60.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            status = page.locator("#collection-status")
            if (
                status.count()
                and status.first.get_attribute("aria-busy") != "true"
                and status.first.locator(".spinner").count() == 0
            ):
                return
        except Exception:  # noqa: BLE001 - HX-Refresh pode navegar durante o polling
            pass
        page.wait_for_timeout(500)
    raise SystemExit("tempo esgotado aguardando a coleta pela UI terminar")


def login_page(page) -> None:
    page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
    page.locator("#login-username").fill(AUTH_USERNAME)
    page.locator("#login-password").fill(AUTH_PASSWORD)
    page.get_by_role("button", name="Entrar").click()
    page.wait_for_load_state("networkidle", timeout=30_000)
    if "/login" in page.url:
        raise SystemExit("login do operador falhou no E2E")


def main() -> int:
    if not ALLOW_WRITES:
        raise SystemExit("Defina E2E_ALLOW_WRITES=1 e use um painel com banco temporário.")

    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("dialog", lambda dialog: dialog.accept())

        if AUTH_USERNAME:
            step("login do operador")
            login_page(page)

        step("dashboard inicial")
        expected_open = export_count(page, "/export.csv", {"status": "ABERTAS"})
        page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
        expect(page.locator("#dashboard-content")).to_be_visible()
        expect(page.locator(ROWS)).to_have_count(expected_open)
        print("  rows:", count_rows(page))

        step("filtro por seguradora (Allianz)")
        expected_allianz = export_count(
            page, "/export.csv", {"status": "ABERTAS", "insurer": "allianz"}
        )
        page.select_option("#insurer", "allianz")
        page.wait_for_function("() => location.search.includes('insurer=allianz')", timeout=15_000)
        expect(page.locator(ROWS)).to_have_count(expected_allianz)
        print("  allianz rows:", count_rows(page))

        step("filtro por seguradora (Bradesco)")
        expected_bradesco = export_count(
            page, "/export.csv", {"status": "ABERTAS", "insurer": "bradesco"}
        )
        page.select_option("#insurer", "bradesco")
        page.wait_for_function("() => location.search.includes('insurer=bradesco')", timeout=15_000)
        expect(page.locator(ROWS)).to_have_count(expected_bradesco)
        print("  bradesco rows:", count_rows(page))

        step("busca textual")
        expected_search = export_count(page, "/export.csv", {"status": "ABERTAS", "q": "Allianz"})
        page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
        page.locator("#q").press_sequentially("Allianz", delay=30)
        expect(page.locator(ROWS)).to_have_count(expected_search)
        print("  busca rows:", count_rows(page))

        step("filtro por produtor")
        page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
        producer_options = page.locator("#producer option")
        if producer_options.count() > 1:
            producer = producer_options.nth(1).get_attribute("value") or ""
            expected_producer = export_count(
                page, "/export.csv", {"status": "ABERTAS", "producer": producer}
            )
            page.select_option("#producer", producer)
            page.wait_for_function("() => location.search.includes('producer=')", timeout=15_000)
            expect(page.locator(ROWS)).to_have_count(expected_producer)
            print("  producer rows:", count_rows(page))
        else:
            print("  sem produtores para filtrar")

        step("ação em lote")
        page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
        open_before_bulk = count_rows(page)
        boxes = page.locator("input[name='pendency_ids'][form='bulk-form']")
        boxes.nth(0).check()
        boxes.nth(1).check()
        expect(page.locator("#bulk-selected-count")).to_have_text("2 selecionadas")
        expect(page.locator("#bulk-apply")).to_be_enabled()
        page.select_option("#bulk-status", "REGULARIZADA")
        page.fill("#bulk-reason", "E2E em lote")
        page.get_by_role("button", name="Aplicar em lote").click()
        expect(page.locator(".flash.success")).to_contain_text(
            "Status alterado para Regularizada em 2 pendências.", timeout=15_000
        )
        expect(page.locator(ROWS)).to_have_count(open_before_bulk - 2, timeout=15_000)
        print("  bulk rows:", count_rows(page))

        step("detalhe da pendência")
        page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
        page.locator(ROWS).first.get_by_role("link", name="Detalhes").click()
        page.wait_for_selector("form[action^='/pendencies/']", timeout=15_000)
        expect(page.get_by_text("Dados da parcela", exact=True)).to_be_visible()
        expect(page.get_by_text("Tratamento", exact=True)).to_be_visible()
        expect(page.get_by_text("Histórico", exact=True)).to_be_visible()

        step("atualização de status pelo detalhe")
        page.select_option("#workflow_status", "EM_ANALISE")
        page.fill("#assigned_to", "Teste E2E")
        page.fill("#action", "Validação Playwright")
        page.fill("#notes", "Teste automatizado do fluxo de tratamento")
        with page.expect_navigation(wait_until="domcontentloaded", timeout=60_000):
            page.get_by_role("button", name="Salvar tratamento").click()
        page.wait_for_url("**/pendencies/*?saved=1", timeout=15_000)
        expect(page.get_by_text("Alterações salvas.")).to_be_visible()
        timeline = page.locator(".timeline").inner_text()
        print("  histórico contém Em análise:", "Em análise" in timeline)

        step("atualização rápida de status na linha (HTMX)")
        page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
        expected_open_now = export_count(page, "/export.csv", {"status": "ABERTAS"})
        expect(page.locator(ROWS)).to_have_count(expected_open_now)
        row = page.locator(ROWS).last
        row.locator("select.status-select").select_option("EM_ANALISE")
        expect(row.locator("select.status-select")).to_have_value("EM_ANALISE", timeout=15_000)
        print("  htmx status ok")

        step("planilha e exportação")
        expected_planilha = export_count(page, "/export-planilha.csv", {"status": "ABERTAS"})
        page.goto(BASE + "/planilha", wait_until="networkidle", timeout=60_000)
        plan_rows = page.locator("table.planilha-table tbody tr")
        expect(plan_rows).to_have_count(expected_planilha)
        print("  planilha rows:", plan_rows.count())
        with page.expect_download(timeout=30_000) as download_info:
            page.get_by_role("link", name="Exportar planilha").click()
        csv_text = Path(download_info.value.path()).read_text(encoding="utf-8")
        table = list(csv.reader(io.StringIO(csv_text), delimiter=";"))
        print("  csv rows:", max(0, len(table) - 1), "colunas:", len(table[0]) if table else 0)

        step("exportação CSV do dashboard")
        page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
        with page.expect_download(timeout=30_000) as download_info:
            page.get_by_role("link", name="Exportar CSV").click()
        csv_text = Path(download_info.value.path()).read_text(encoding="utf-8")
        table = list(csv.reader(io.StringIO(csv_text), delimiter=";"))
        print("  csv rows:", max(0, len(table) - 1))

        step("plugins e coleta pela UI")
        page.goto(BASE + "/plugins", wait_until="networkidle", timeout=60_000)
        body = page.locator("body").inner_text()
        print("  allianz listada:", "Allianz Seguros" in body)
        print("  bradesco listado:", "Bradesco Seguros" in body)
        expect(page.get_by_text("Adicionar seguradora", exact=True)).to_be_visible()
        expect(page.locator("article.plugin-card .plugin-onboarding").first).to_be_visible()
        onboarding_text = page.locator("article.plugin-card .plugin-onboarding").first.inner_text()
        print(
            "  onboarding pronto:",
            "Pronto para produção" in onboarding_text or "Pronto para homologar" in onboarding_text,
        )
        card = page.locator("article.plugin-card", has_text="Allianz Seguros")
        card.get_by_role("button", name="Coletar agora").click(no_wait_after=True, timeout=10_000)
        page.wait_for_url("**/plugins?**", timeout=180_000)
        page.wait_for_load_state("domcontentloaded", timeout=30_000)
        wait_collection_finished(page)
        body = page.locator("body").inner_text()
        print(
            "  coleta pendente de intervenção:",
            any(label in body for label in ("Reconexão pendente", "Aguardando intervenção")),
        )
        print("  coleta renovando:", "Renovando conexão" in body)

        step("runs")
        page.goto(BASE + "/runs", wait_until="networkidle", timeout=60_000)
        first_text = page.locator("table.data tbody tr").first.inner_text()
        registered = any(
            label in first_text
            for label in (
                "Reconexão pendente",
                "Aguardando intervenção",
                "Sucesso",
                "Atualização parcial",
                "Não atualizada",
            )
        )
        print("  run allianz:", "Allianz Seguros" in first_text)
        print("  run registrada:", registered)

        step("health")
        response = page.request.get(BASE + "/health")
        health = response.json()
        print(
            "  health status:",
            response.status,
            "db:",
            health.get("database"),
            "state:",
            health.get("status"),
        )

        step("fim")
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
