from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

from corretor.application.dto import CollectionOutcome
from corretor.domain.enums import RunStatus
from corretor.interfaces.cli import _print_outcomes, main


def test_print_outcomes_sinaliza_falha(capsys) -> None:
    outcomes = [
        CollectionOutcome(
            insurer_slug="demo",
            insurer_name="Seguradora Demo",
            status=RunStatus.FAILED,
            error="portal indisponível",
        )
    ]

    assert _print_outcomes(outcomes) is False
    assert "erro: portal indisponível" in capsys.readouterr().out


def test_print_outcomes_sinaliza_sucesso(capsys) -> None:
    outcomes = [
        CollectionOutcome(
            insurer_slug="demo",
            insurer_name="Seguradora Demo",
            status=RunStatus.SUCCESS,
        )
    ]

    assert _print_outcomes(outcomes) is True
    assert "[OK]" in capsys.readouterr().out


def test_print_outcomes_sinaliza_parcial(capsys) -> None:
    outcomes = [
        CollectionOutcome(
            insurer_slug="demo",
            insurer_name="Seguradora Demo",
            status=RunStatus.PARTIAL,
            error="parcelas em atraso: timeout",
        )
    ]

    assert _print_outcomes(outcomes) is False
    assert "[PARCIAL]" in capsys.readouterr().out


def test_cli_purge_evidence(monkeypatch, tmp_path, capsys) -> None:
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    old = evidence_dir / "000001-demo.json"
    old.write_text("{}", encoding="utf-8")
    timestamp = (datetime.now(UTC) - timedelta(days=91)).timestamp()
    os.utime(old, (timestamp, timestamp))

    monkeypatch.setenv("EVIDENCE_DIR", str(evidence_dir))
    monkeypatch.setenv("DISCOVERY_DIR", str(tmp_path / "discovery"))
    monkeypatch.setenv("EVIDENCE_RETENTION_DAYS", "90")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")

    assert main(["purge-evidence"]) == 0
    assert not old.exists()
    assert "1 evidência(s) removida(s)" in capsys.readouterr().out


def test_cli_credentials_portal_desconhecido(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setenv("DISCOVERY_DIR", str(tmp_path / "discovery"))

    assert main(["credentials", "status", "inexistente"]) == 2
    assert "portal não suportado" in capsys.readouterr().out


def test_cli_purge_data_executa_comando(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setenv("DISCOVERY_DIR", str(tmp_path / "discovery"))
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))

    assert main(["purge-data"]) == 0
    output = capsys.readouterr().out
    assert "evento(s)" in output and "pendência(s)" in output


def test_cli_backup_cria_arquivo(monkeypatch, tmp_path, capsys) -> None:
    backups = tmp_path / "backups"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("BACKUP_DIR", str(backups))
    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setenv("DISCOVERY_DIR", str(tmp_path / "discovery"))

    assert main(["backup"]) == 0
    output = capsys.readouterr().out
    files = list(backups.glob("corretor-*.db"))
    assert len(files) == 1
    assert str(files[0]) in output

    destination = tmp_path / "manual.db"
    assert main(["backup", str(destination)]) == 0
    assert destination.exists()


def test_cli_purge_evidence_remove_screenshot_de_sessao(monkeypatch, tmp_path, capsys) -> None:
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    old = sessions_dir / "bradesco-renewal.png"
    old.write_bytes(b"conteudo-sensivel")
    timestamp = (datetime.now(UTC) - timedelta(days=91)).timestamp()
    os.utime(old, (timestamp, timestamp))

    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path / "evidence"))
    monkeypatch.setenv("DISCOVERY_DIR", str(tmp_path / "discovery"))
    monkeypatch.setenv("EVIDENCE_RETENTION_DAYS", "90")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("BRADESCO_STATE_PATH", str(sessions_dir / "bradesco.json"))

    assert main(["purge-evidence"]) == 0
    assert not old.exists()
    assert "1 evidência(s) removida(s)" in capsys.readouterr().out
