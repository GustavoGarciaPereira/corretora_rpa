from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from corretor.application.dto import PendencyFilters
from corretor.infrastructure.persistence.models import (
    InstallmentModel,
    PendencyModel,
    PolicyModel,
)
from corretor.interfaces.web.app import create_app


def test_lista_e_exportacao_nao_truncam_em_1000(settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        container = app.state.container
        with container.session() as store:
            insurer = store.create_insurer("demo", "Seguradora Demo", "demo")
            now = container.clock.now()
            policy = PolicyModel(
                insurer_id=insurer.id,
                kind="PARCELA",
                policy_number="CARTEIRA",
                insured_name="Carteira Fictícia",
                branch="Auto",
                producer="Beto",
            )
            store.session.add(policy)
            store.session.flush()
            for index in range(1005):
                installment = InstallmentModel(
                    policy_id=policy.id,
                    number=index + 1,
                    due_date=date(2026, 11, 1),
                    amount_cents=1_000,
                    first_seen_at=now,
                    last_seen_at=now,
                    is_active=True,
                )
                installment.pendency = PendencyModel(
                    workflow_status="DETECTADA",
                    created_at=now,
                    updated_at=now,
                )
                store.session.add(installment)
            store.session.commit()

            views = store.list_pendencies(PendencyFilters(), container.clock.today())
            assert len(views) == 1005

        response = client.get("/export-planilha.csv")

        assert response.status_code == 200
        lines = response.text.removeprefix("\ufeff").splitlines()
        assert len(lines) == 1006
