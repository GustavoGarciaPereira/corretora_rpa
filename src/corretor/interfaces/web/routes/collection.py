from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from corretor.infrastructure.container import Container

from ..dependencies import get_container, get_templates

router = APIRouter()


@router.get("/collection/status/{job_id}", response_class=HTMLResponse)
def collection_status(
    job_id: str,
    request: Request,
    mode: str = "dashboard",
    container: Container = Depends(get_container),
    templates: Jinja2Templates = Depends(get_templates),
):
    collection_mode = "plugins" if mode == "plugins" else "dashboard"
    job = container.jobs.get(job_id)
    if job is None:
        if request.headers.get("HX-Request") == "true":
            response = templates.TemplateResponse(
                request=request,
                name="partials/collection_status_missing.html",
                context={"request": request, "mode": collection_mode},
            )
            if collection_mode == "plugins":
                response.headers["HX-Refresh"] = "true"
            return response
        raise HTTPException(status_code=404, detail="atualização não encontrada")
    response = templates.TemplateResponse(
        request=request,
        name="partials/collection_status.html",
        context={
            "request": request,
            "job": job,
            "mode": collection_mode,
        },
    )
    if job.terminal:
        if collection_mode == "plugins":
            response.headers["HX-Refresh"] = "true"
        else:
            response.headers["HX-Trigger"] = "collection-finished"
    return response


__all__ = ["router"]
