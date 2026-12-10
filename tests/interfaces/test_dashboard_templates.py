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
