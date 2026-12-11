from . import collection, dashboard, export, health, pendencies, planilha, plugins, runs, sessions

ROUTERS = (
    dashboard.router,
    collection.router,
    pendencies.router,
    planilha.router,
    sessions.router,
    runs.router,
    plugins.router,
    export.router,
    health.router,
)

__all__ = ["ROUTERS"]
