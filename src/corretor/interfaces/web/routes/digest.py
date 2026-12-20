from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates

from corretor.application.dto import PendencyFilters
from corretor.application.logic import redact_urls
from corretor.domain.enums import InsurerState
from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..dependencies import get_container, get_store, get_templates
from ..filters import datetimebr
from .common import attention_detail

router = APIRouter()

DIGEST_STATES = frozenset(
    {
        InsurerState.FAILED,
        InsurerState.PARTIAL,
        InsurerState.NEEDS_ATTENTION,
        InsurerState.STALE,
        InsurerState.NEVER_COLLECTED,
    }
)


def _digest_data(store: SqlAlchemyStore, container: Container) -> dict:
    now = container.clock.now()
    today = container.clock.today()
    stale_before = container.stale_before()
    health = store.list_insurer_health(stale_before)
    rows = []
    alerts = []
    for item in health:
        summary = store.summary(today, stale_before, PendencyFilters(insurer_slug=item.slug))
        rows.append(
            {
                "health": item,
                "open_count": summary.total_open,
                "overdue_count": summary.overdue,
            }
        )
        if item.state in DIGEST_STATES:
            alerts.append(
                {
                    "slug": item.slug,
                    "name": item.name,
                    "state": item.state,
                    "detail": attention_detail(item),
                    "error": redact_urls(item.last_error),
                    "when": item.last_run_at,
                }
            )
    auto = container.auto_collection_status()
    if auto["warning"]:
        alerts.append(
            {
                "slug": "",
                "name": "Coleta automática",
                "state": InsurerState.PARTIAL
                if not auto["scheduler"]["enabled"]
                else InsurerState.FAILED,
                "detail": auto["warning"],
                "error": "",
                "when": None,
            }
        )
    plugin_errors = container.plugins.errors
    if plugin_errors:
        alerts.append(
            {
                "slug": "",
                "name": "Plugins",
                "state": InsurerState.FAILED,
                "detail": "Há plugin(s) com erro de carregamento. Veja Seguradoras.",
                "error": "",
                "when": None,
            }
        )
    scheduler = auto["scheduler"]
    next_run = scheduler.get("next_run_at")
    return {
        "generated_at": now,
        "today": today,
        "rows": rows,
        "alerts": alerts,
        "auto_collection": auto,
        "scheduler": {
            "enabled": scheduler["enabled"],
            "running": scheduler["running"],
            "next_run_at": next_run,
            "schedule": scheduler["schedule"],
        },
        "plugin_errors": len(plugin_errors),
        "ready_plugins": auto["ready"],
        "discovery_plugins": auto["discovery"],
    }


def _digest_text(data: dict) -> str:
    lines = [
        "Corretor RPA — Resumo operacional",
        f"Gerado em: {datetimebr(data['generated_at'])}",
        f"Status: {'Atenção' if data['alerts'] else 'Em dia'}",
    ]
    scheduler = data["scheduler"]
    if scheduler["running"]:
        lines.append(
            "Coleta automática: ativa (próxima execução "
            f"{datetimebr(scheduler['next_run_at'])}; {scheduler['schedule']})"
        )
    elif scheduler["enabled"]:
        lines.append("Coleta automática: configurada, mas sem execução")
    else:
        lines.append("Coleta automática: desligada")
    ready = ", ".join(data["ready_plugins"]) or "nenhuma"
    lines.append(f"Seguradoras prontas: {ready}")
    if data["discovery_plugins"]:
        lines.append(f"Em homologação: {', '.join(data['discovery_plugins'])}")
    lines.append("")
    lines.append("Alertas:")
    if not data["alerts"]:
        lines.append("- Nenhum alerta operacional.")
    else:
        for alert in data["alerts"]:
            when = f" (última tentativa {datetimebr(alert['when'])})" if alert["when"] else ""
            lines.append(f"- {alert['name']} [{alert['state'].label}]{when}: {alert['detail']}")
            if alert["error"]:
                lines.append(f"  Erro: {alert['error']}")
    lines.append("")
    lines.append("Seguradoras:")
    if not data["rows"]:
        lines.append("- Nenhuma seguradora cadastrada.")
    for row in data["rows"]:
        item = row["health"]
        last_success = datetimebr(item.last_success_at)
        lines.append(
            f"- {item.name} [{item.state.label}]: "
            f"abertas={row['open_count']}, vencidas={row['overdue_count']}, "
            f"último sucesso={last_success}"
        )
    return "\n".join(lines) + "\n"


@router.get("/digest", response_class=HTMLResponse)
def digest(
    request: Request,
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    context = {"request": request, **_digest_data(store, container)}
    return templates.TemplateResponse(request=request, name="digest.html", context=context)


@router.get("/digest.txt", response_class=PlainTextResponse)
def digest_text(
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
):
    response = PlainTextResponse(
        _digest_text(_digest_data(store, container)),
        headers={"Cache-Control": "no-store"},
    )
    return response
