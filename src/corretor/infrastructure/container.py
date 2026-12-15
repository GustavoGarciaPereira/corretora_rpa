from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

import corretor.plugins
from corretor.application.dto import CollectionOutcome
from corretor.application.services import CollectionService, PendencyService
from corretor.domain.entities import PluginContext
from corretor.domain.enums import RunStatus

from .allianz_renewal import AllianzRenewalManager
from .clock import SystemClock
from .config import BASE_DIR, Settings
from .evidence import FileEvidenceStore
from .evidence.retention import purge_capture_dirs, purge_files_older_than
from .file_security import (
    apply_private_umask,
    ensure_private_dir,
    warn_if_sensitive_paths_exposed,
)
from .jobs import CollectionJobRunner
from .persistence import Database, SqlAlchemyStore
from .plugins import PluginRegistry
from .renewal import SessionRenewalManager
from .scheduling import daily_collection_trigger

logger = logging.getLogger(__name__)

AUTO_RENEW_SLUGS = frozenset({"bradesco", "allianz"})


class Container:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = Database(settings.database_url)
        self.evidence = FileEvidenceStore(settings.evidence_dir)
        self.clock = SystemClock(settings.timezone)
        builtin_plugins = Path(corretor.plugins.__file__).resolve().parent
        plugin_dirs = [builtin_plugins, *settings.plugin_path_list]
        self.plugins = PluginRegistry(
            plugin_dirs,
            context=PluginContext(settings=settings.plugin_context),
        )
        self.renewal = SessionRenewalManager(settings)
        self.allianz_renewal = AllianzRenewalManager(settings)
        self.renewals = {
            "bradesco": self.renewal,
            "allianz": self.allianz_renewal,
        }
        self.jobs = CollectionJobRunner(self)
        self._scheduler: BackgroundScheduler | None = None

    def init_db(self) -> None:
        apply_private_umask()
        ensure_private_dir(self.settings.evidence_dir)
        self.db.create_all()

    def initialize(self) -> None:
        self.init_db()
        with self.session() as store:
            recovered = store.fail_running_runs(
                self.clock.now(),
                "execução interrompida pelo reinício do painel",
            )
        if recovered:
            logger.warning("%s execução(ões) interrompida(s) marcada(s) como falha", recovered)
        self.purge_evidence()
        self._warn_exposed_paths()
        if self.settings.seed_demo:
            self.seed_demo()

    def _warn_exposed_paths(self) -> None:
        state_paths = [self.settings.bradesco_state_path, self.settings.allianz_state_path]
        candidates = [
            BASE_DIR / ".env",
            self.settings.evidence_dir,
            self.settings.discovery_dir,
            *state_paths,
            *(path.parent for path in state_paths),
        ]
        warn_if_sensitive_paths_exposed(candidates)

    @contextmanager
    def session(self) -> Iterator[SqlAlchemyStore]:
        with self.db.session() as session:
            yield SqlAlchemyStore(session)

    def collection_service(self, store: SqlAlchemyStore) -> CollectionService:
        return CollectionService(
            store=store,
            provider=self.plugins,
            evidence=self.evidence,
            clock=self.clock,
        )

    def pendency_service(self, store: SqlAlchemyStore) -> PendencyService:
        return PendencyService(store=store, clock=self.clock)

    def seed_demo(self) -> None:
        with self.session() as store:
            for manifest in self.plugins.manifests():
                if manifest.status != "ready" or manifest.requires_session:
                    continue
                insurer = store.get_insurer_by_slug(manifest.slug)
                if insurer is None:
                    insurer = store.create_insurer(
                        slug=manifest.slug,
                        name=manifest.name,
                        adapter=manifest.slug,
                        active=True,
                    )
                if insurer.last_success_at is None:
                    self.collection_service(store).collect(manifest.slug)

    def _auto_renew_available(self, slug: str) -> bool:
        manager = self.renewals.get(slug)
        return manager is not None and manager.auto_available()

    def collectable_insurers(self, *, include_discovery: bool = False) -> list[tuple[str, str]]:
        """Seguradoras que podem ser coletadas, na ordem do cadastro."""
        manifests = {manifest.slug: manifest for manifest in self.plugins.manifests()}
        with self.session() as store:
            insurers = list(store.list_active_insurers())
        collectable: list[tuple[str, str]] = []
        for insurer in insurers:
            manifest = manifests.get(insurer.slug)
            if manifest is None or manifest.status == "disabled":
                continue
            if manifest.status == "ready" or (include_discovery and manifest.status == "discovery"):
                collectable.append((insurer.slug, insurer.name))
        return collectable

    def _start_auto_renew(self, slug: str) -> bool:
        manager = self.renewals.get(slug)
        if manager is None:
            return False
        logger.info("sessão expirada em %s; tentando renovação automática", slug)
        status = manager.start(auto=True, respect_cooldown=True)
        if status.status in {"running", "success"}:
            return True
        logger.warning(
            "renovação automática não iniciada para %s: %s",
            slug,
            status.message,
        )
        return False

    def collect(
        self,
        slug: str,
        *,
        auto_renew: bool = True,
        wait_for_renewal: bool = True,
    ) -> CollectionOutcome:
        try:
            with self.session() as store:
                service = self.collection_service(store)
                service.ensure_insurer(slug)
                outcome = service.collect(slug)
            if (
                outcome.status is not RunStatus.NEEDS_ATTENTION
                or not auto_renew
                or not self._auto_renew_available(slug)
            ):
                return outcome
            manager = self.renewals.get(slug)
            if manager is None:
                return outcome
            if wait_for_renewal:
                renewal = manager.auto_renew()
                if renewal.status == "success":
                    with self.session() as store:
                        outcome = self.collection_service(store).collect(slug)
                return outcome
            if self._start_auto_renew(slug):
                return replace(outcome, renewal_started=True)
            return outcome
        finally:
            self.purge_evidence()

    def collect_all(
        self,
        *,
        auto_renew: bool = True,
        wait_for_renewal: bool = True,
    ) -> list[CollectionOutcome]:
        try:
            with self.session() as store:
                outcomes = self.collection_service(store).collect_all()
            if not auto_renew:
                return outcomes
            renewable = [
                outcome
                for outcome in outcomes
                if outcome.status is RunStatus.NEEDS_ATTENTION
                and self._auto_renew_available(outcome.insurer_slug)
            ]
            if not renewable:
                return outcomes
            renewable_slugs = sorted({outcome.insurer_slug for outcome in renewable})
            if wait_for_renewal:
                renewed: set[str] = set()
                for slug in renewable_slugs:
                    manager = self.renewals.get(slug)
                    if manager is None:
                        continue
                    logger.info("sessão expirada em %s; tentando renovação automática", slug)
                    renewal = manager.auto_renew()
                    if renewal.status == "success":
                        renewed.add(slug)
                    else:
                        logger.warning(
                            "renovação automática de %s não concluída: %s",
                            slug,
                            renewal.message,
                        )
                if renewed:
                    logger.info("sessão renovada automaticamente; repetindo coleta")
                    with self.session() as store:
                        outcomes = self.collection_service(store).collect_all()
                return outcomes
            started: set[str] = set()
            for slug in renewable_slugs:
                if self._start_auto_renew(slug):
                    started.add(slug)
            if not started:
                return outcomes
            return [
                replace(outcome, renewal_started=True)
                if outcome.insurer_slug in started
                else outcome
                for outcome in outcomes
            ]
        finally:
            self.purge_evidence()

    def mark_overdue(self) -> int:
        with self.session() as store:
            return self.pendency_service(store).mark_overdue()

    def purge_evidence(self) -> int:
        now = self.clock.now()
        cutoff = now - timedelta(days=self.settings.evidence_retention_days)
        screenshot_cutoff = now - timedelta(days=self.settings.screenshot_retention_days)
        evidence_removed = self.evidence.purge_older_than(cutoff)
        screenshots_removed = 0
        state_dirs = {
            self.settings.bradesco_state_path.parent,
            self.settings.allianz_state_path.parent,
        }
        for directory in state_dirs:
            screenshots_removed += purge_files_older_than(directory, "*.png", screenshot_cutoff)
        discovery_removed = purge_capture_dirs(
            self.settings.discovery_dir,
            self.settings.evidence_retention_days,
            now=now,
        )
        removed = evidence_removed + screenshots_removed + discovery_removed
        if removed:
            logger.info(
                "expurgo: %s evidência(s), %s screenshot(s) e %s captura(s) removido(s)",
                evidence_removed,
                screenshots_removed,
                discovery_removed,
            )
        return removed

    def stale_before(self) -> datetime:
        return self.clock.now() - timedelta(hours=self.settings.stale_after_hours)

    def run_daily_job(self) -> None:
        outcomes = self.collect_all()
        overdue = self.mark_overdue()
        purged = self.purge_evidence()
        successes = sum(1 for outcome in outcomes if outcome.ok)
        partials = sum(1 for outcome in outcomes if outcome.partial)
        logger.info(
            "coleta diária: %s sucesso(s), %s parcial(is), %s falha(s), "
            "%s vencida(s) marcada(s), %s evidência(s) expurgada(s)",
            successes,
            partials,
            len(outcomes) - successes - partials,
            overdue,
            purged,
        )

    def start_scheduler(self) -> None:
        if not self.settings.enable_scheduler or self._scheduler is not None:
            return
        timezone = ZoneInfo(self.settings.timezone)
        scheduler = BackgroundScheduler(timezone=timezone)
        scheduler.add_job(
            self.run_daily_job,
            daily_collection_trigger(self.settings),
            id="daily_collection",
            max_instances=1,
            coalesce=True,
        )
        scheduler.start()
        self._scheduler = scheduler
        logger.info(
            "scheduler ativo: %02d:%02d (%s)",
            self.settings.scheduler_hour,
            self.settings.scheduler_minute,
            self.settings.timezone,
        )

    def shutdown(self) -> None:
        self.jobs.shutdown()
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
