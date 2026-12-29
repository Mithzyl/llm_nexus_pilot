"""Give new standard requests a one-shot lease without guessing historical ownership."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_0057"
down_revision = "20261226_0056"
branch_labels = None
depends_on = None


def upgrade():
    """Create the independent executor pulse and indexed standard request expiry queue."""
    op.create_table(
        "standard_executions",
        sa.Column("run_id", sa.String(36), sa.ForeignKey("llm_runs.run_id"), primary_key=True),
        sa.Column("owner", sa.String(36), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempt_id", sa.String(36)),
        sa.Column("dispatch_permitted", sa.Boolean, nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("interruption", sa.String(40)),
    )
    op.create_index("ix_standard_expiry", "standard_executions", ["closed_at", "expires_at"])
    op.create_table(
        "worker_heartbeats",
        sa.Column("owner", sa.String(64), primary_key=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stopped_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_worker_heartbeats_last_seen_at", "worker_heartbeats", ["last_seen_at"])


def downgrade():
    """Require an explicit export before discarding any request ownership records."""
    if op.get_bind().execute(sa.text("SELECT 1 FROM standard_executions LIMIT 1")).first():
        raise RuntimeError("Export and clear standard executions before downgrade")
    op.drop_table("worker_heartbeats")
    op.drop_table("standard_executions")
