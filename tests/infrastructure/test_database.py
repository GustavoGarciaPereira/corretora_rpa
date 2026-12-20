from __future__ import annotations

import os
import stat
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from corretor.infrastructure.persistence import Database
from corretor.infrastructure.persistence.models import Base, InsurerModel


def test_migrate_cria_schema_e_ativa_wal(settings) -> None:
    database = Database(settings.database_url)

    database.migrate()

    tables = set(inspect(database.engine).get_table_names())
    assert {"alembic_version", "insurers", "policies", "installments", "pendencies"} <= tables
    with database.engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == (
            "0002_audit_retention"
        )
        event_columns = {
            row[1] for row in connection.execute(text("PRAGMA table_info(pendency_events)"))
        }
        run_columns = {
            row[1] for row in connection.execute(text("PRAGMA table_info(collection_runs)"))
        }
        assert {"actor", "changes"} <= event_columns
        assert "origin" in run_columns
        assert connection.execute(text("PRAGMA journal_mode")).scalar().lower() == "wal"
        assert connection.execute(text("PRAGMA busy_timeout")).scalar() == 5000
        assert connection.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_migrate_carimba_banco_legado_sem_perder_dados(settings) -> None:
    legacy_engine = create_engine(settings.database_url)
    Base.metadata.create_all(legacy_engine)
    with Session(legacy_engine) as session:
        session.add(
            InsurerModel(
                slug="demo",
                name="Seguradora Demo",
                adapter="demo",
                active=True,
            )
        )
        session.commit()
    legacy_engine.dispose()

    database = Database(settings.database_url)
    database.migrate()

    assert "alembic_version" in inspect(database.engine).get_table_names()
    with database.session() as session:
        assert session.query(InsurerModel).filter_by(slug="demo").one().name == "Seguradora Demo"
    with database.engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == (
            "0002_audit_retention"
        )


def test_backup_database_copia_dados_e_restringe_permissoes(container, settings) -> None:
    with container.session() as store:
        store.create_insurer("demo", "Seguradora Demo", "demo")

    path = container.backup_database()

    assert path.exists()
    assert path.parent == settings.backup_directory
    assert path.name.startswith("corretor-")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700

    restored = Database(f"sqlite:///{path}")
    with restored.session() as session:
        insurer = session.query(InsurerModel).filter_by(slug="demo").one()
        assert insurer.name == "Seguradora Demo"


def test_backup_database_remove_backups_alem_da_retencao(container, settings) -> None:
    settings.backup_directory.mkdir(parents=True, exist_ok=True)
    old = settings.backup_directory / "corretor-antigo.db"
    old.write_bytes(b"antigo")
    old_time = (datetime.now(UTC) - timedelta(days=31)).timestamp()
    os.utime(old, (old_time, old_time))

    path = container.backup_database()

    assert path.exists()
    assert not old.exists()
