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
from corretor.domain.enums import RunOrigin, RunStatus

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
from .plugin_config import build_plugin_context
from .plugins import PluginRegistry
from .scheduling import daily_collection_trigger
from .session_factory import build_renewal_managers, resolve_renewal_profile

logger = logging.getLogger(__name__)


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
            context_factory=lambda manifest: build_plugin_context(settings, [manifest]),
        )
        self.renewals = build_renewal_managers(settings, self.plugins.manifests())
        self.jobs = CollectionJobRunner(self, timeout_s=settings.collection_timeout_s)
        self._scheduler: BackgroundScheduler | None = None

    @property
    def renewal(self):
        """Compatibilidade: gerenciador de renovação do Bradesco."""
        return self.renewals.get("bradesco")

    @property
    def allianz_renewal(self):
        """Compatibilidade: gerenciador de renovação da Allianz."""
        return self.renewals.get("allianz")

    def session_state_path(self, slug: str) -> Path | None:
        manager = self.renewals.get(slug)
        if manager is not None:
            return manager.state_path
        manifest = next(
            (item for item in self.plugins.manifests() if item.slug == slug),
            None,
        )
        if manifest is None or manifest.session is None:
            return None
        return resolve_renewal_profile(self.settings, manifest).state_path

    def init_db(self) -> None:
        apply_private_umask()
        ensure_private_dir(self.settings.evidence_dir)
        ensure_private_dir(self.settings.backup_directory)
        self.db.migrate()

    def initialize(self) -> None:
        self.init_db()
        with self.session() as store:
            recovered = store.fail_running_runs(
                self.clock.now(),
                "execução interrompida pelo reinício do painel",
            )
        if recovered:
            logger.warning("%s execução(ões) interrompida(s) marcada(s) como falha", recovered)
        if self.settings.environment == "production":
            self.ensure_session_insurers()
        self._recover_renewals()
        self.purge_evidence()
        self._warn_exposed_paths()
        if self.settings.seed_demo:
            self.seed_demo()

    def ensure_session_insurers(self) -> int:
        """Garante linha em ``insurers`` para plugins com sessão em instalação limpa."""
        created = 0
        with self.session() as store:
            for manifest in self.plugins.manifests():
                if not manifest.requires_session or manifest.status == "disabled":
                    continue
                if store.get_insurer_by_slug(manifest.slug) is not None:
                    continue
                store.create_insurer(
                    slug=manifest.slug,
                    name=manifest.name,
                    adapter=manifest.slug,
                    active=True,
                )
                created += 1
        if created:
            logger.info("%s seguradora(s) com sessão registrada(s) na inicialização", created)
        return created

    def backup_database(self, destination: Path | None = None) -> Path:
        """Copia o banco SQLite em segurança e aplica a retenção de backups."""
        now = self.clock.now()
        if destination is None:
            directory = self.settings.backup_directory
            ensure_private_dir(directory)
            stamp = now.strftime("%Y%m%d-%H%M%S")
            candidate = directory / f"corretor-{stamp}.db"
            counter = 2
            while candidate.exists():
                candidate = directory / f"corretor-{stamp}-{counter}.db"
                counter += 1
            destination = candidate
        path = self.db.backup_to(destination)
        cutoff = now - timedelta(days=self.settings.backup_retention_days)
        removed = purge_files_older_than(
            self.settings.backup_directory,
            "corretor-*.db",
            cutoff,
        )
        if removed:
            logger.info("backup: %s arquivo(s) antigo(s) removido(s)", removed)
        return path

    def _recover_renewals(self) -> None:
        for slug, manager in self.renewals.items():
            status = manager.recover()
            if status.status in {"error", "captcha", "credentials"} and "expir" in status.message:
                logger.warning("renovação de %s: %s", slug, status.message)

    def _warn_exposed_paths(self) -> None:
        state_paths = [manager.state_path for manager in self.renewals.values()]
        candidates = [
            BASE_DIR / ".env",
            self.settings.evidence_dir,
            self.settings.discovery_dir,
            self.settings.backup_directory,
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
            anomaly_min_items=self.settings.snapshot_anomaly_min_items,
            anomaly_drop_ratio=self.settings.snapshot_anomaly_drop_ratio,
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
                    self.collection_service(store).collect(
                        manifest.slug, origin=RunOrigin.SYSTEM.value
                    )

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

    def abort_collection(self, slug: str) -> None:
        """Interrompe efeitos colaterais de uma coleta que excedeu o timeout."""
        manager = self.renewals.get(slug)
        if manager is not None:
            manager.stop("coleta excedeu o tempo limite; renovação interrompida")
        with self.session() as store:
            insurer = store.get_insurer_by_slug(slug)
            if insurer is None or insurer.id is None:
                return
            failed = store.fail_running_runs(
                self.clock.now(),
                "coleta excedeu o tempo limite; execução interrompida",
                insurer_id=insurer.id,
            )
        if failed:
            logger.warning(
                "coleta de %s excedeu o tempo limite; %s execução(ões) marcada(s) como falha",
                slug,
                failed,
            )

    def collect(
        self,
        slug: str,
        *,
        auto_renew: bool = True,
        wait_for_renewal: bool = True,
        origin: str = RunOrigin.CLI.value,
    ) -> CollectionOutcome:
        try:
            with self.session() as store:
                service = self.collection_service(store)
                service.ensure_insurer(slug)
                outcome = service.collect(slug, origin=origin)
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
                        outcome = self.collection_service(store).collect(slug, origin=origin)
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
        origin: str = RunOrigin.CLI.value,
    ) -> list[CollectionOutcome]:
        try:
            with self.session() as store:
                outcomes = self.collection_service(store).collect_all(origin=origin)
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
                        outcomes = self.collection_service(store).collect_all(origin=origin)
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
        state_dirs = {manager.state_path.parent for manager in self.renewals.values()}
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
        try:
            self.purge_expired_data()
        except Exception:  # noqa: BLE001 - retenção não pode derrubar a coleta/startup
            logger.exception("falha no expurgo de dados antigos do banco")
        return removed

    def purge_expired_data(self) -> dict[str, int]:
        now = self.clock.now()
        data_cutoff = now - timedelta(days=self.settings.data_retention_days)
        closed_cutoff = now - timedelta(days=self.settings.closed_pendency_retention_days)
        with self.session() as store:
            purged = store.purge_expired(data_cutoff, closed_cutoff)
        if any(purged.values()):
            logger.info(
                "expurgo do banco: %s evento(s), %s execução(ões), %s pendência(s) antiga(s)",
                purged.get("events", 0),
                purged.get("runs", 0),
                purged.get("pendencies", 0),
            )
        return purged

    def stale_before(self) -> datetime:
        return self.clock.now() - timedelta(hours=self.settings.stale_after_hours)

    def run_daily_job(self) -> None:
        job = self.jobs.submit_all(
            include_discovery=False,
            auto_renew=True,
            origin=RunOrigin.SCHEDULER.value,
        )
        finished = self.jobs.wait(job.id, timeout=self.settings.collection_timeout_s + 60)
        outcomes = list(finished.outcomes) if finished is not None else []
        if finished is None or not finished.terminal:
            logger.warning(
                "coleta diária não terminou dentro do tempo limite de %ss",
                self.settings.collection_timeout_s,
            )
        overdue = self.mark_overdue()
        purged = self.purge_evidence()
        try:
            backup_path = self.backup_database()
        except Exception:  # noqa: BLE001 - backup não pode derrubar a coleta diária
            logger.exception("falha ao gerar backup do banco")
            backup_path = None
        successes = sum(1 for outcome in outcomes if outcome.ok)
        partials = sum(1 for outcome in outcomes if outcome.partial)
        logger.info(
            "coleta diária: %s sucesso(s), %s parcial(is), %s falha(s), "
            "%s vencida(s) marcada(s), %s evidência(s) expurgada(s), backup=%s",
            successes,
            partials,
            len(outcomes) - successes - partials,
            overdue,
            purged,
            backup_path or "falhou",
        )
        if finished is not None and finished.error:
            logger.warning("coleta diária: %s", finished.error)

    def scheduler_status(self) -> dict[str, object]:
        scheduler = self._scheduler
        running = bool(scheduler is not None and scheduler.running)
        next_run_at = None
        if running and scheduler is not None:
            job = scheduler.get_job("daily_collection")
            if job is not None and job.next_run_time is not None:
                next_run_at = job.next_run_time
        return {
            "enabled": self.settings.enable_scheduler,
            "running": running,
            "next_run_at": next_run_at,
            "next_run_at_iso": next_run_at.isoformat() if next_run_at is not None else None,
            "schedule": (
                f"{self.settings.scheduler_hour:02d}:{self.settings.scheduler_minute:02d} "
                f"({self.settings.timezone}; {self.settings.scheduler_days})"
            ),
        }

    def auto_collection_status(self) -> dict[str, object]:
        manifests = self.plugins.manifests()
        visible = [
            manifest
            for manifest in manifests
            if self.settings.environment == "development" or manifest.slug != "demo"
        ]
        ready = [manifest.name for manifest in visible if manifest.status == "ready"]
        discovery = [manifest.name for manifest in visible if manifest.status == "discovery"]
        disabled = [manifest.name for manifest in visible if manifest.status == "disabled"]
        scheduler = self.scheduler_status()
        warning = ""
        homologation = ", ".join(discovery)
        if not scheduler["enabled"]:
            warning = "Atualização automática desligada (ENABLE_SCHEDULER=false)."
            if not ready and discovery:
                warning += (
                    " Nenhuma seguradora pronta para coleta automática; "
                    f"em homologação: {homologation}."
                )
        elif not scheduler["running"]:
            warning = "Agendador configurado, mas não está em execução."
        elif not ready and discovery:
            warning = (
                f"Nenhuma seguradora pronta para coleta automática; em homologação: {homologation}."
            )
        return {
            "scheduler": scheduler,
            "active": bool(scheduler["running"] and ready),
            "ready": ready,
            "discovery": discovery,
            "disabled": disabled,
            "warning": warning,
        }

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
            misfire_grace_time=3600,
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
        for manager in self.renewals.values():
            try:
                manager.stop()
            except Exception:  # noqa: BLE001 - shutdown não pode falhar
                logger.exception("falha ao encerrar renovação no shutdown")
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
