from __future__ import annotations

from pathlib import Path

from bs4 import BeautifulSoup

TEMPLATES = Path(__file__).resolve().parents[2] / "src/corretor/interfaces/web/templates"
DASHBOARD_TARGET = "#dashboard-content"


def test_acoes_do_dashboard_trocam_o_conteudo_interno() -> None:
    """O partial não inclui o wrapper; outerHTML removeria o alvo do HTMX."""
    paths = [
        TEMPLATES / "dashboard.html",
        TEMPLATES / "partials" / "dashboard_content.html",
        TEMPLATES / "partials" / "renewal_watch_status.html",
    ]

    for path in paths:
        soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
        targets = soup.find_all(attrs={"hx-target": DASHBOARD_TARGET})
        assert targets, f"nenhum alvo {DASHBOARD_TARGET} em {path.name}"
        for element in targets:
            swap = element.get("hx-swap")
            assert swap in {None, "innerHTML"}, (
                f"{path.name}: {element.name} usa hx-swap={swap!r}; "
                "o partial não repõe o wrapper #dashboard-content"
            )


def test_progresso_da_coleta_usa_progress_sem_estilo_inline() -> None:
    path = TEMPLATES / "partials" / "collection_status.html"
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")

    progress = soup.find("progress")
    assert progress is not None
    assert progress.get("class") == ["progress"]
    assert soup.find(attrs={"style": True}) is None


def test_tabelas_operacionais_tem_caption_e_labels_para_cards_mobile() -> None:
    row_soup = BeautifulSoup(
        (TEMPLATES / "partials" / "row.html").read_text(encoding="utf-8"),
        "html.parser",
    )
    labels = [td.get("data-label") for td in row_soup.select("td")]
    assert labels == [
        "Selecionar",
        "Seguradora",
        "Tipo",
        "Segurado / Apólice",
        "Parcela",
        "Vencimento",
        "Valor",
        "Status",
        "Ação / Prazo",
        "Produtor",
        "Ações",
    ]

    for name in (
        "partials/table.html",
        "partials/planilha_content.html",
        "partials/runs_table.html",
    ):
        soup = BeautifulSoup((TEMPLATES / name).read_text(encoding="utf-8"), "html.parser")
        caption = soup.find("caption")
        assert caption is not None, name
        assert caption.get_text(strip=True), name


def test_acoes_do_dashboard_incluem_filtros_e_status_dispara_refresh() -> None:
    dashboard = (TEMPLATES / "dashboard.html").read_text(encoding="utf-8")
    content = (TEMPLATES / "partials" / "dashboard_content.html").read_text(encoding="utf-8")
    watch = (TEMPLATES / "partials" / "renewal_watch_status.html").read_text(encoding="utf-8")
    assert dashboard.count('hx-include="#filters"') >= 3
    assert 'hx-post="/collect/{{ item.slug }}"' in content
    assert 'hx-include="#filters"' in content
    assert 'hx-include="#filters"' in watch
    assert 'hx-trigger="collection-finished from:body, status-changed from:body"' in dashboard


def test_planilha_tem_colunas_fixas_e_wrapper_proprio() -> None:
    soup = BeautifulSoup(
        (TEMPLATES / "partials" / "planilha_content.html").read_text(encoding="utf-8"),
        "html.parser",
    )
    assert soup.select_one(".table-wrap.planilha-wrap") is not None
    assert soup.select_one("th.sticky-col-left") is not None
    assert soup.select_one("th.sticky-col-right") is not None
    first_td = soup.select_one("tbody tr td")
    last_td = soup.select_one("tbody tr td:last-child")
    assert first_td is not None and "sticky-col-left" in first_td.get("class", [])
    assert last_td is not None and "sticky-col-right" in last_td.get("class", [])

    page_source = (TEMPLATES / "planilha.html").read_text(encoding="utf-8")
    assert "{% block main_class %}container-wide{% endblock %}" in page_source


def test_filtros_disparam_change_apenas_nos_selects() -> None:
    """O change do blur da busca não pode disparar o GET e deslocar os botões."""
    for name in ("dashboard.html", "planilha.html", "runs.html"):
        soup = BeautifulSoup((TEMPLATES / name).read_text(encoding="utf-8"), "html.parser")
        form = soup.find("form", id="filters")
        assert form is not None, name
        assert form.get("hx-trigger") == "change from:(#filters select)", name


def test_htmx_nao_aplica_estilo_inline_sob_csp() -> None:
    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert '"includeIndicatorStyles": false' in base
    assert '"attributesToSettle": ["class"]' in base
