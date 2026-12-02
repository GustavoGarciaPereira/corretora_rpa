from __future__ import annotations

from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger

from .config import Settings


def daily_collection_trigger(settings: Settings) -> CronTrigger:
    """Cria o gatilho da coleta diária, restrito aos dias configurados."""

    return CronTrigger(
        day_of_week=settings.scheduler_days,
        hour=settings.scheduler_hour,
        minute=settings.scheduler_minute,
        timezone=ZoneInfo(settings.timezone),
    )
