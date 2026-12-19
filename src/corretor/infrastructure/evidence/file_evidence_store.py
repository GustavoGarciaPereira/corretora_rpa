from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..file_security import ensure_private_dir, write_private_text
from .retention import purge_files_older_than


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
        ensure_private_dir(self.base_dir)
        suffix = "-error" if error is not None else ""
        path = self.base_dir / f"{run_id:06d}-{insurer_slug}{suffix}.json"
        document = {
            "run_id": run_id,
            "insurer_slug": insurer_slug,
            "saved_at": datetime.now(UTC).isoformat(),
            "error": error,
            "payload": payload,
        }
        write_private_text(
            path,
            json.dumps(document, ensure_ascii=False, indent=2, default=str),
        )
        return str(path)

    def purge_older_than(self, cutoff: datetime) -> int:
        """Remove evidências JSON com data de modificação anterior ao corte."""
        return purge_files_older_than(self.base_dir, "*.json", cutoff)
