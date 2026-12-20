from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from corretor.domain.enums import WorkflowStatus
from corretor.infrastructure.persistence.models import (
    CollectionRunModel,
    InstallmentModel,
    PendencyEventModel,
    PendencyModel,
)


def test_purge_expired_remove_eventos_runs_e_fechadas_antigas(container) -> None:
    container.seed_demo()
    now = container.clock.now()
    old = now - timedelta(days=800)
    with container.session() as store:
        store.session.execute(PendencyEventModel.__table__.update().values(created_at=old))
        store.session.execute(CollectionRunModel.__table__.update().values(started_at=old))
        pendency = store.session.scalars(select(PendencyModel)).first()
        assert pendency is not None
        pendency.workflow_status = WorkflowStatus.REGULARIZADA.value
        pendency.updated_at = old
        installment = store.session.get(InstallmentModel, pendency.installment_id)
        assert installment is not None
        installment.is_active = False
        policy_id = installment.policy_id
        store.session.commit()

        result = store.purge_expired(
            data_cutoff=now - timedelta(days=365),
            closed_cutoff=now - timedelta(days=730),
        )

        assert result["events"] >= 1
        assert result["runs"] == 1
        assert result["pendencies"] == 1
        assert store.session.scalar(select(func.count(PendencyEventModel.id))) == 0
        assert store.session.scalar(select(func.count(CollectionRunModel.id))) == 0
        assert store.session.get(PendencyModel, pendency.id) is None
        assert store.session.get(InstallmentModel, installment.id) is None
        assert store.session.scalar(select(func.count(PendencyModel.id))) >= 1
        assert policy_id is not None


def test_purge_evidence_tambem_expurga_dados_antigos(container) -> None:
    container.seed_demo()
    old = container.clock.now() - timedelta(days=800)
    with container.session() as store:
        store.session.execute(PendencyEventModel.__table__.update().values(created_at=old))
        store.session.commit()
    container.purge_evidence()
    with container.session() as store:
        assert store.session.scalar(select(func.count(PendencyEventModel.id))) == 0
