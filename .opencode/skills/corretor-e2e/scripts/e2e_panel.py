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
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("PANEL_URL", "http://127.0.0.1:6061").rstrip("/")
ALLOW_WRITES = os.environ.get("E2E_ALLOW_WRITES") == "1"
HEADLESS = os.environ.get("E2E_HEADLESS") == "1"
ROWS = "tr[id^='pendency-']"


def step(name: str) -> None:
    print(f"[e2e] {name}", flush=True)


def count_rows(page) -> int:
    return page.locator(ROWS).count()


def main() -> int:
    if not ALLOW_WRITES:
        raise SystemExit("Defina E2E_ALLOW_WRITES=1 e use um painel com banco temporário.")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=HEADLESS, channel="chrome")
        page = browser.new_page(viewport={"width": 1440, "height": 1000})

        step("dashboard inicial")
        page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
        expect(page.locator("#dashboard-content")).to_be_visible()
        expect(page.locator(ROWS)).to_have_count(7)
        print("  rows:", count_rows(page))

        step("filtro por seguradora (Allianz)")
        page.select_option("#insurer", "allianz")
        page.wait_for_function("() => location.search.includes('insurer=allianz')", timeout=15_000)
        expect(page.locator(ROWS)).to_have_count(3)
        print("  allianz rows:", count_rows(page))

        step("filtro por seguradora (Bradesco)")
        page.select_option("#insurer", "bradesco")
        page.wait_for_function("() => location.search.includes('insurer=bradesco')", timeout=15_000)
        expect(page.locator(ROWS)).to_have_count(4)
        print("  bradesco rows:", count_rows(page))

        step("busca textual")
        page.goto(BASE + "/", wait_until="networkidle", timeout=60_000)
        page.locator("#q").press_sequentially("Allianz", delay=30)
        expect(page.locator(ROWS)).to_have_count(3)
        print("  busca rows:", count_rows(page))

        step("detalhe da pendência")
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
        expect(page.locator(ROWS)).to_have_count(7)
        row = page.locator(ROWS).last
        row.locator("select.status-select").select_option("EM_ANALISE")
        expect(row.locator("select.status-select")).to_have_value("EM_ANALISE", timeout=15_000)
        print("  htmx status ok")

        step("planilha e exportação")
        page.goto(BASE + "/planilha", wait_until="networkidle", timeout=60_000)
        plan_rows = page.locator("table.planilha-table tbody tr")
        expect(plan_rows).to_have_count(7)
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
        card = page.locator("article.plugin-card", has_text="Allianz Seguros")
        card.get_by_role("button", name="Coletar agora").click(no_wait_after=True, timeout=10_000)
        page.wait_for_url("**/plugins?**", timeout=180_000)
        page.wait_for_load_state("domcontentloaded", timeout=30_000)
        body = page.locator("body").inner_text()
        print("  coleta aguardando:", "Aguardando intervenção" in body)
        print("  coleta renovando:", "Renovando conexão" in body)

        step("runs")
        page.goto(BASE + "/runs", wait_until="networkidle", timeout=60_000)
        first_text = page.locator("table.data tbody tr").first.inner_text()
        registered = "Aguardando intervenção" in first_text or "Sucesso" in first_text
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
