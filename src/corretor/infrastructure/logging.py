from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_var: ContextVar[str] = ContextVar("request_id", default="")


def get_request_id() -> str:
    return request_id_var.get()


class JsonFormatter(logging.Formatter):
    """Formata logs em JSON com request-id e campos operacionais seguros."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = getattr(record, "request_id", "") or request_id_var.get()
        if request_id:
            payload["request_id"] = request_id
        for field in ("method", "path", "status", "duration_ms"):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        if not getattr(record, "request_id", ""):
            record.request_id = request_id_var.get()
        return super().format(record)


def configure_logging(level: str, log_format: str = "json") -> None:
    numeric = getattr(logging, level.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(numeric)
    handler = next(
        (item for item in root.handlers if getattr(item, "_corretor_handler", False)),
        None,
    )
    if handler is None:
        handler = logging.StreamHandler()
        handler._corretor_handler = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    handler.setLevel(numeric)
    if (log_format or "json").lower() == "text":
        handler.setFormatter(
            TextFormatter(
                "%(asctime)s %(levelname)s %(name)s: %(message)s [request_id=%(request_id)s]"
            )
        )
    else:
        handler.setFormatter(JsonFormatter())
