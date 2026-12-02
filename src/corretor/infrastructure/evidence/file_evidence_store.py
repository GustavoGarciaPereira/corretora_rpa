from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class FileEvidenceStore:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir

    def save(
        self,
        run_id: int,
        insurer_slug: str,
        payload: dict[str, Any],
        error: str | None = None,
    ) -> str:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        path = self.base_dir / f"{run_id:06d}-{insurer_slug}.json"
        document = {
            "run_id": run_id,
            "insurer_slug": insurer_slug,
            "saved_at": datetime.now(UTC).isoformat(),
            "error": error,
            "payload": payload,
        }
        path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        return str(path)

    def purge_older_than(self, cutoff: datetime) -> int:
        """Remove evidências JSON com data de modificação anterior ao corte."""
        if not self.base_dir.exists():
            return 0
        cutoff_timestamp = self._timestamp(cutoff)
        removed = 0
        for path in self.base_dir.glob("*.json"):
            if not path.is_file():
                continue
            try:
                if path.stat().st_mtime < cutoff_timestamp:
                    path.unlink()
                    removed += 1
            except OSError:
                logger.exception("falha ao remover evidência antiga: %s", path)
        return removed

    @staticmethod
    def _timestamp(value: datetime) -> float:
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.timestamp()
