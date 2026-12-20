from . import (
    collection,
    dashboard,
    digest,
    export,
    health,
    pendencies,
    planilha,
    plugins,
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
    digest.router,
    export.router,
    health.router,
)

__all__ = ["ROUTERS"]
