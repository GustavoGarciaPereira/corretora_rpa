from . import (
    collection,
    dashboard,
    digest,
    export,
    health,
    pendencies,
    planilha,
    plugins,
    reports,
    runs,
    sessions,
)

ROUTERS = (
    dashboard.router,
    collection.router,
    pendencies.router,
    planilha.router,
    sessions.router,
    runs.router,
    plugins.router,
    reports.router,
    digest.router,
    export.router,
    health.router,
)

__all__ = ["ROUTERS"]
