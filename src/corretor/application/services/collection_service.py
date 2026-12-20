from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import datetime

from corretor.domain.entities import (
    AdapterFetchResult,
    AdapterManifest,
    CollectionRun,
    Insurer,
)
from corretor.domain.enums import PendencyKind, RunStatus
from corretor.domain.errors import (
    AdapterError,
    AdapterNotConfigured,
    AdapterSessionExpired,
    CollectionInProgressError,
    NotFoundError,
)
from corretor.domain.ports import InsurerAdapter, ReportedInsurerAdapter

from ..dto import CollectionOutcome
from ..logic.diff import compute_diff
from ..logic.normalization import normalize_items
from ..logic.redaction import redact_urls
from ..logic.snapshot_anomaly import detect_snapshot_anomaly, format_snapshot_anomaly
from ..ports import AdapterProvider, EvidenceStore, Store
from .collection_lock_registry import DEFAULT_COLLECTION_LOCKS, CollectionLockRegistry

logger = logging.getLogger(__name__)


class CollectionService:
    def __init__(
        self,
        store: Store,
        provider: AdapterProvider,
        evidence: EvidenceStore,
        clock,
        locks: CollectionLockRegistry | None = None,
        anomaly_min_items: int = 4,
        anomaly_drop_ratio: float = 0.5,
    ) -> None:
        self.store = store
        self.provider = provider
        self.evidence = evidence
        self.clock = clock
        self.locks = locks or DEFAULT_COLLECTION_LOCKS
        self.anomaly_min_items = anomaly_min_items
        self.anomaly_drop_ratio = anomaly_drop_ratio

    def _manifest(self, slug: str) -> AdapterManifest | None:
        for manifest in self.provider.manifests():
            if manifest.slug == slug:
                return manifest
        return None

    def _fetch(self, adapter: InsurerAdapter) -> AdapterFetchResult:
        if isinstance(adapter, ReportedInsurerAdapter):
            return adapter.fetch_pending_report()
        return AdapterFetchResult(
            items=tuple(adapter.fetch_pending()),
            completed_kinds=frozenset(PendencyKind),
        )

    def ensure_insurer(self, slug: str) -> Insurer:
        insurer = self.store.get_insurer_by_slug(slug)
        if insurer is not None:
            return insurer
        manifest = self._manifest(slug)
        if manifest is None:
            raise NotFoundError(f"plugin não encontrado: {slug}")
        return self.store.create_insurer(
            slug=manifest.slug,
            name=manifest.name,
            adapter=manifest.slug,
            active=True,
        )

    def collect(self, slug: str, origin: str = "manual") -> CollectionOutcome:
        with self.locks.hold(slug) as acquired:
            if not acquired:
                raise CollectionInProgressError(f"coleta já em andamento: {slug}")
            return self._collect(slug, origin)

    def _collect(self, slug: str, origin: str = "manual") -> CollectionOutcome:
        insurer = self.store.get_insurer_by_slug(slug)
        if insurer is None:
            raise NotFoundError(f"seguradora não cadastrada: {slug}")
        if insurer.id is None:
            raise AdapterError(f"seguradora sem id: {slug}")

        manifest = self._manifest(slug)
        if manifest is not None and manifest.status == "discovery":
            logger.warning("coleta manual de plugin em descoberta: %s", slug)

        started = self.clock.now()
        run: CollectionRun = self.store.start_run(insurer.id, started, origin=origin)
        if run.id is None:
            raise AdapterError("não foi possível criar a execução de coleta")

        raw_evidence_path = ""
        try:
            if manifest is not None and manifest.status == "disabled":
                raise AdapterNotConfigured(f"plugin {slug} está desativado")
            adapter = self.provider.get(slug)
            fetched = self._fetch(adapter)
            items = normalize_items(fetched.items)
            snapshot = self.store.load_snapshot(insurer.id)
            anomalies = detect_snapshot_anomaly(
                snapshot,
                items,
                fetched.completed_kinds,
                fetched.completed_windows,
                min_items=self.anomaly_min_items,
                drop_ratio=self.anomaly_drop_ratio,
            )
            error_parts = [redact_urls(item) for item in fetched.errors]
            if anomalies:
                error_parts.append(redact_urls(format_snapshot_anomaly(anomalies)))
            error = "; ".join(error_parts)
            raw_evidence_path = self.evidence.save(
                run_id=run.id,
                insurer_slug=slug,
                payload={
                    "raw": [asdict(item) for item in fetched.items],
                    "normalized": [asdict(item) for item in items],
                    "completed_kinds": sorted(kind.value for kind in fetched.completed_kinds),
                    "completed_windows": {
                        kind.value: {
                            "start": window.start.isoformat(),
                            "end": window.end.isoformat(),
                        }
                        for kind, window in fetched.completed_windows.items()
                    },
                    "source_errors": list(fetched.errors),
                    "snapshot_anomalies": {
                        kind.value: {"previous": previous, "incoming": current}
                        for kind, (previous, current) in anomalies.items()
                    },
                },
            )
            regularizable_kinds = frozenset(
                kind for kind in fetched.completed_kinds if kind not in anomalies
            )
            diff = compute_diff(
                snapshot,
                items,
                completed_kinds=regularizable_kinds,
                regularization_windows=fetched.completed_windows,
            )
            stats = self.store.apply_diff(insurer.id, diff, started, origin=origin)
            finished = self.clock.now()
            status = RunStatus.PARTIAL if fetched.is_partial or anomalies else RunStatus.SUCCESS
            self.store.finish_run(
                run_id=run.id,
                status=status,
                finished_at=finished,
                items_found=len(items),
                new_count=stats.new_count,
                resolved_count=stats.resolved_count,
                error=error,
                evidence_path=raw_evidence_path,
            )
            self.store.set_insurer_run_times(
                insurer.id,
                finished,
                finished if status is RunStatus.SUCCESS else None,
            )
            return CollectionOutcome(
                insurer_slug=slug,
                insurer_name=insurer.name,
                status=status,
                items_found=len(items),
                new_count=stats.new_count,
                resolved_count=stats.resolved_count,
                error=error,
            )
        except AdapterSessionExpired as exc:
            return self._fail(
                insurer,
                run,
                started,
                exc,
                RunStatus.NEEDS_ATTENTION,
                evidence_path=raw_evidence_path,
            )
        except Exception as exc:  # noqa: BLE001 - falha deve ser registrada, não engolida
            logger.exception("falha na coleta de %s", slug)
            return self._fail(
                insurer,
                run,
                started,
                exc,
                RunStatus.FAILED,
                evidence_path=raw_evidence_path,
            )

    def collect_all(self, origin: str = "manual") -> list[CollectionOutcome]:
        manifests = {manifest.slug: manifest for manifest in self.provider.manifests()}
        outcomes: list[CollectionOutcome] = []
        for insurer in self.store.list_active_insurers():
            manifest = manifests.get(insurer.slug)
            if manifest is None:
                logger.warning(
                    "coleta automática ignora %s: plugin não carregado",
                    insurer.slug,
                )
                continue
            if manifest.status != "ready":
                logger.info(
                    "coleta automática ignora %s: status do plugin é %s",
                    insurer.slug,
                    manifest.status,
                )
                continue
            try:
                outcomes.append(self.collect(insurer.slug, origin=origin))
            except CollectionInProgressError:
                logger.info("coleta de %s já em andamento; ignorando nesta rodada", insurer.slug)
            except Exception as exc:  # noqa: BLE001
                logger.exception("falha ao coletar %s", insurer.slug)
                outcomes.append(
                    CollectionOutcome(
                        insurer_slug=insurer.slug,
                        insurer_name=insurer.name,
                        status=RunStatus.FAILED,
                        error=redact_urls(str(exc)),
                    )
                )
        return outcomes

    def _fail(
        self,
        insurer: Insurer,
        run: CollectionRun,
        started: datetime,
        exc: Exception,
        status: RunStatus,
        *,
        evidence_path: str = "",
    ) -> CollectionOutcome:
        finished = self.clock.now()
        error = redact_urls(str(exc) or exc.__class__.__name__)
        error_evidence_path = ""
        if run.id is not None:
            payload: dict[str, object] = {
                "error": error,
                "error_type": exc.__class__.__name__,
            }
            if evidence_path:
                payload["raw_evidence_path"] = evidence_path
            details = getattr(exc, "evidence", None)
            if isinstance(details, dict) and details:
                payload["details"] = details
            try:
                error_evidence_path = self.evidence.save(
                    run_id=run.id,
                    insurer_slug=insurer.slug,
                    payload=payload,
                    error=error,
                )
            except Exception:  # noqa: BLE001 - evidência não pode esconder a falha original
                logger.exception("falha ao salvar evidência de %s", insurer.slug)
            self.store.finish_run(
                run_id=run.id,
                status=status,
                finished_at=finished,
                items_found=0,
                new_count=0,
                resolved_count=0,
                error=error,
                evidence_path=evidence_path or error_evidence_path,
            )
        if insurer.id is not None:
            self.store.set_insurer_run_times(insurer.id, started, None)
        return CollectionOutcome(
            insurer_slug=insurer.slug,
            insurer_name=insurer.name,
            status=status,
            error=error,
        )
