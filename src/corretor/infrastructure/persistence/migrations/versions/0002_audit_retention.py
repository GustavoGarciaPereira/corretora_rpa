"""auditoria de eventos e origem das coletas

Revision ID: 0002_audit_retention
Revises: 0001_baseline
Create Date: 2026-12-19 21:30:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_audit_retention"
down_revision: str | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    event_columns = {column["name"] for column in inspector.get_columns("pendency_events")}
    if "actor" not in event_columns or "changes" not in event_columns:
        with op.batch_alter_table("pendency_events") as batch_op:
            if "actor" not in event_columns:
                batch_op.add_column(
                    sa.Column("actor", sa.String(length=120), nullable=False, server_default="")
                )
            if "changes" not in event_columns:
                batch_op.add_column(
                    sa.Column("changes", sa.Text(), nullable=False, server_default="")
                )
    run_columns = {column["name"] for column in inspector.get_columns("collection_runs")}
    if "origin" not in run_columns:
        with op.batch_alter_table("collection_runs") as batch_op:
            batch_op.add_column(
                sa.Column("origin", sa.String(length=32), nullable=False, server_default="")
            )


def downgrade() -> None:
    with op.batch_alter_table("collection_runs") as batch_op:
        batch_op.drop_column("origin")
    with op.batch_alter_table("pendency_events") as batch_op:
        batch_op.drop_column("changes")
        batch_op.drop_column("actor")
