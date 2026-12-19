from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

import corretor
from corretor.application.dto import InsurerHealth
from corretor.domain.enums import InsurerState
from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..dependencies import get_container, get_store

logger = logging.getLogger(__name__)

router = APIRouter()

CRITICAL_STATES = frozenset(
    {
        InsurerState.FAILED,
        InsurerState.PARTIAL,
        InsurerState.NEEDS_ATTENTION,
        InsurerState.STALE,
    }
)


@router.get("/health")
@router.get("/healthz")
def healthz(
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
):
    database_ok = container.db.ping()
    health: list[InsurerHealth] = []
    if database_ok:
        try:
            health = store.list_insurer_health(container.stale_before())
        except SQLAlchemyError:
            logger.exception("health: falha ao consultar o banco")
            database_ok = False
    attention = [item.slug for item in health if item.state.needs_attention]
    critical = [item.slug for item in health if item.state in CRITICAL_STATES]
    stale = [item.slug for item in health if item.state is InsurerState.STALE]
    failed = [item.slug for item in health if item.state is InsurerState.FAILED]
    partial = [item.slug for item in health if item.state is InsurerState.PARTIAL]
    needs_attention = [item.slug for item in health if item.state is InsurerState.NEEDS_ATTENTION]
    never_collected = [item.slug for item in health if item.state is InsurerState.NEVER_COLLECTED]
    plugin_errors = len(container.plugins.errors)
    if not database_ok:
        status = "unavailable"
    elif critical or plugin_errors:
        status = "degraded"
    else:
        status = "ok"

    auto = container.auto_collection_status()
    scheduler = auto["scheduler"]
    scheduler_payload = {
        "enabled": scheduler["enabled"],
        "running": scheduler["running"],
        "next_run_at": scheduler["next_run_at_iso"],
        "schedule": scheduler["schedule"],
    }

    job = container.jobs.running()
    job_payload = None
    if job is not None:
        started = job.started_at or job.created_at
        age_s = None
        if started is not None:
            age_s = round((container.clock.now() - started).total_seconds(), 1)
        job_payload = {
            "id": job.id,
            "status": job.status.value,
            "current_slug": job.current_slug,
            "started_at": started.isoformat() if started is not None else None,
            "age_s": age_s,
            "completed": job.completed,
            "total": job.total,
        }

    renewals_running = [
        slug for slug, manager in container.renewals.items() if manager.status().status == "running"
    ]
    warnings: list[str] = []
    if not scheduler_payload["enabled"]:
        warnings.append("scheduler_disabled")
    elif not scheduler_payload["running"]:
        warnings.append("scheduler_not_running")
    if not auto["ready"]:
        warnings.append("no_ready_plugins")
    if never_collected:
        warnings.append("never_collected_insurers")
    if not database_ok:
        warnings.append("database_unavailable")

    return JSONResponse(
        {
            "status": status,
            "version": corretor.__version__,
            "database": database_ok,
            "attention_insurers": attention,
            "critical_insurers": critical,
            "stale_insurers": stale,
            "failed_insurers": failed,
            "partial_insurers": partial,
            "needs_attention_insurers": needs_attention,
            "never_collected_insurers": never_collected,
            "plugin_errors": plugin_errors,
            "warnings": warnings,
            "scheduler": scheduler_payload,
            "collection": {
                "running": job is not None,
                "queued": container.jobs.queued_count(),
                "timeout_s": container.jobs.timeout_s,
                "job": job_payload,
            },
            "renewals_running": renewals_running,
            "plugins": {
                "ready": auto["ready"],
                "discovery": auto["discovery"],
                "disabled": auto["disabled"],
                "errors": plugin_errors,
            },
        },
        status_code=200 if status == "ok" else 503,
    )
