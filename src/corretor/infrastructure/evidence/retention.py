from __future__ import annotations

import logging
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)


def timestamp(value: datetime) -> float:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.timestamp()


def purge_files_older_than(directory: Path, pattern: str, cutoff: datetime) -> int:
    """Remove arquivos do padrão cujo mtime seja anterior ao corte."""
    if not directory.exists():
        return 0
    cutoff_timestamp = timestamp(cutoff)
    removed = 0
    for path in directory.glob(pattern):
        if not path.is_file():
            continue
        try:
            if path.stat().st_mtime < cutoff_timestamp:
                path.unlink()
                removed += 1
        except OSError:
            logger.exception("falha ao remover arquivo antigo: %s", path)
    return removed


def purge_capture_dirs(
    output_root: Path,
    retention_days: int,
    *,
    now: datetime | None = None,
) -> int:
    """Remove capturas de descoberta em ``<slug>/<timestamp>/`` além da retenção."""
    if retention_days <= 0:
        return 0
    root = Path(output_root).expanduser()
    if not root.exists():
        return 0
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    cutoff = moment - timedelta(days=retention_days)
    removed = 0
    for slug_dir in root.iterdir():
        if not slug_dir.is_dir():
            continue
        for capture in slug_dir.iterdir():
            if not capture.is_dir():
                continue
            try:
                modified = datetime.fromtimestamp(capture.stat().st_mtime, tz=UTC)
            except OSError:
                continue
            if modified < cutoff:
                try:
                    shutil.rmtree(capture)
                except OSError:
                    logger.exception("falha ao remover captura antiga: %s", capture)
                    continue
                removed += 1
    return removed


__all__ = ["purge_capture_dirs", "purge_files_older_than", "timestamp"]
