from __future__ import annotations

import json
import logging

from fastapi.testclient import TestClient

from corretor.infrastructure.logging import JsonFormatter, request_id_var
from corretor.interfaces.web.app import create_app


def test_json_formatter_inclui_request_id_e_campos_da_requisicao() -> None:
    token = request_id_var.set("req-12345678")
    try:
        record = logging.LogRecord(
            "corretor.teste",
            logging.INFO,
            __file__,
            1,
            "olá %s",
            ("mundo",),
            None,
        )
        record.request_id = "req-12345678"
        record.method = "GET"
        record.path = "/health"
        record.status = 200
        record.duration_ms = 12.5

        payload = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)

    assert payload["level"] == "INFO"
    assert payload["logger"] == "corretor.teste"
    assert payload["message"] == "olá mundo"
    assert payload["request_id"] == "req-12345678"
    assert payload["method"] == "GET"
    assert payload["path"] == "/health"
    assert payload["status"] == 200
    assert payload["duration_ms"] == 12.5


def test_json_formatter_usa_contextvar_e_inclui_excecao() -> None:
    token = request_id_var.set("req-contexto")
    try:
        try:
            raise ValueError("falha fictícia")
        except ValueError:
            record = logging.LogRecord(
                "corretor.teste",
                logging.ERROR,
                __file__,
                1,
                "erro",
                (),
                exc_info=__import__("sys").exc_info(),
            )
        payload = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)

    assert payload["request_id"] == "req-contexto"
    assert "ValueError: falha fictícia" in payload["exception"]


def test_middleware_devolve_request_id_e_loga_campos(settings, caplog) -> None:
    app = create_app(settings.model_copy(update={"log_level": "INFO"}))
    with TestClient(app) as client:
        caplog.set_level(logging.INFO, logger="corretor.interfaces.web.app")
        response = client.get("/health", headers={"X-Request-ID": "req-teste-12345"})
        generated = client.get("/health", headers={"X-Request-ID": "bad id"})

    assert response.status_code == 200
    assert response.headers["x-request-id"] == "req-teste-12345"
    records = [
        record
        for record in caplog.records
        if getattr(record, "request_id", "") == "req-teste-12345"
    ]
    assert records
    latest = records[-1]
    assert latest.method == "GET"
    assert latest.path == "/health"
    assert latest.status == 200
    assert isinstance(latest.duration_ms, float)

    generated_id = generated.headers["x-request-id"]
    assert generated_id != "bad id"
    assert len(generated_id) == 32
