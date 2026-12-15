from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from ..file_security import PRIVATE_DIR_MODE, secure_file
from .models import Base


class Database:
    def __init__(self, url: str) -> None:
        parsed = make_url(url)
        self._sqlite_path: Path | None = None
        if parsed.drivername.startswith("sqlite") and parsed.database not in (None, ":memory:"):
            self._sqlite_path = Path(parsed.database).expanduser().resolve()
            self._sqlite_path.parent.mkdir(
                parents=True,
                exist_ok=True,
                mode=PRIVATE_DIR_MODE,
            )

        connect_args = (
            {"check_same_thread": False} if parsed.drivername.startswith("sqlite") else {}
        )
        self.engine = create_engine(url, future=True, connect_args=connect_args)
        self.session_factory = sessionmaker(
            bind=self.engine, expire_on_commit=False, class_=Session
        )

        if parsed.drivername.startswith("sqlite"):

            @event.listens_for(self.engine, "connect")
            def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

    def create_all(self) -> None:
        Base.metadata.create_all(self.engine)
        if self._sqlite_path is not None:
            secure_file(self._sqlite_path)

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
