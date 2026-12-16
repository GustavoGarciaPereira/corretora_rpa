from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

import corretor
from corretor.domain.enums import InsurerState
from corretor.infrastructure.container import Container
from corretor.infrastructure.persistence import SqlAlchemyStore

from ..dependencies import get_container, get_store

router = APIRouter()


@router.get("/health")
@router.get("/healthz")
def healthz(
    store: SqlAlchemyStore = Depends(get_store),
    container: Container = Depends(get_container),
):
    database_ok = container.db.ping()
    health = store.list_insurer_health(container.stale_before())
    attention = [item.slug for item in health if item.state.needs_attention]
    stale = [item.slug for item in health if item.state is InsurerState.STALE]
    failed = [item.slug for item in health if item.state is InsurerState.FAILED]
    partial = [item.slug for item in health if item.state is InsurerState.PARTIAL]
    needs_attention = [item.slug for item in health if item.state is InsurerState.NEEDS_ATTENTION]
    never_collected = [item.slug for item in health if item.state is InsurerState.NEVER_COLLECTED]
    plugin_errors = len(container.plugins.errors)
    status = "ok" if database_ok and not attention and not plugin_errors else "degraded"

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

    return JSONResponse(
        {
            "status": status,
            "version": corretor.__version__,
            "database": database_ok,
            "attention_insurers": attention,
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
        status_code=200 if database_ok else 503,
    )
