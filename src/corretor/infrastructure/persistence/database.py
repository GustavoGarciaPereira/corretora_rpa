from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from ..file_security import ensure_private_dir, secure_file

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


class Database:
    def __init__(self, url: str) -> None:
        parsed = make_url(url)
        self._sqlite_path: Path | None = None
        self._is_sqlite = parsed.drivername.startswith("sqlite")
        if self._is_sqlite and parsed.database not in (None, ":memory:"):
            self._sqlite_path = Path(parsed.database).expanduser().resolve()
            ensure_private_dir(self._sqlite_path.parent)

        connect_args: dict[str, object] = {}
        if self._is_sqlite:
            connect_args = {"check_same_thread": False, "timeout": 30}
        self.engine = create_engine(
            url,
            future=True,
            connect_args=connect_args,
            pool_pre_ping=True,
        )
        self.session_factory = sessionmaker(
            bind=self.engine, expire_on_commit=False, class_=Session
        )

        if self._is_sqlite:

            @event.listens_for(self.engine, "connect")
            def _configure_sqlite(dbapi_connection, _connection_record) -> None:
                cursor = dbapi_connection.cursor()
                try:
                    cursor.execute("PRAGMA foreign_keys=ON")
                    cursor.execute("PRAGMA busy_timeout=5000")
                    cursor.execute("PRAGMA journal_mode=WAL")
                    cursor.fetchone()
                    cursor.execute("PRAGMA synchronous=NORMAL")
                finally:
                    cursor.close()

    @property
    def sqlite_path(self) -> Path | None:
        """Caminho do arquivo SQLite (``None`` para memória ou outros bancos)."""
        return self._sqlite_path

    def _alembic_config(self) -> Config:
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS_DIR))
        config.attributes["database_url"] = self.engine.url.render_as_string(hide_password=False)
        return config

    def migrate(self) -> None:
        """Aplica as migrações Alembic, carimbando bancos anteriores ao baseline."""
        config = self._alembic_config()
        tables = set(inspect(self.engine).get_table_names())
        if "alembic_version" not in tables and "insurers" in tables:
            command.stamp(config, "0001_baseline")
        command.upgrade(config, "head")
        if self._sqlite_path is not None:
            secure_file(self._sqlite_path)

    def backup_to(self, destination: Path) -> Path:
        """Gera uma cópia consistente do banco SQLite usando a API de backup."""
        if self._sqlite_path is None:
            raise ValueError("backup disponível apenas para banco SQLite em arquivo")
        if not self._sqlite_path.exists():
            raise FileNotFoundError(f"banco não encontrado: {self._sqlite_path}")
        destination = destination.expanduser().resolve()
        ensure_private_dir(destination.parent)
        source_conn = sqlite3.connect(self._sqlite_path)
        dest_conn = sqlite3.connect(destination)
        try:
            source_conn.backup(dest_conn)
        finally:
            dest_conn.close()
            source_conn.close()
        secure_file(destination)
        return destination

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self.session_factory()
        try:
            yield session
        finally:
            session.close()

    def ping(self) -> bool:
        try:
            with self.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return True
        except Exception:  # noqa: BLE001
            return False
