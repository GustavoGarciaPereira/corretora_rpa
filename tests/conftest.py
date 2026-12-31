from __future__ import annotations

from collections.abc import Iterator

import pytest

from corretor.infrastructure.config import Settings
from corretor.infrastructure.container import Container


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        environment="development",
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        evidence_dir=tmp_path / "evidence",
        discovery_dir=tmp_path / "discovery",
        backup_dir=tmp_path / "backups",
        panel_allowed_hosts="localhost,127.0.0.1,[::1],testserver,testclient",
        auth_enabled=False,
        enable_scheduler=False,
        seed_demo=False,
        plugin_paths="",
        bradesco_state_path=tmp_path / "bradesco-state.json",
        allianz_state_path=tmp_path / "allianz-state.json",
        bradesco_auto_login_enabled=False,
        allianz_auto_login_enabled=False,
        session_renewal_local_only=False,
        background_collection_enabled=False,
        log_level="WARNING",
    )


@pytest.fixture
def container(settings: Settings) -> Container:
    instance = Container(settings)
    instance.init_db()
    return instance


@pytest.fixture
def store(container: Container) -> Iterator:
    with container.session() as session:
        yield session
