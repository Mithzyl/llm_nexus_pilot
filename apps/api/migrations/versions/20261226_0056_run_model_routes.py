"""Persist approved default routing decisions without assigning pools to existing Runs."""

import sqlalchemy as sa
from alembic import op

revision = "20261226_0056"
down_revision = "20261226_0055"
branch_labels = None
depends_on = None


def upgrade():
    """Route only new logical requests; keep the selected target and sanitized decisions."""
    op.create_table(
        "llm_run_model_routes",
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("llm_runs.run_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "pool_id", sa.String(64), sa.ForeignKey("llm_model_pools.pool_id"), nullable=False
        ),
        sa.Column("pool_version", sa.Integer, nullable=False),
        sa.Column("entry_point", sa.String(16), nullable=False),
        sa.Column("target", sa.String(193), nullable=False),
        sa.Column("requirements_json", sa.JSON, nullable=False),
        sa.Column("decisions_json", sa.JSON, nullable=False),
        sa.Column("rejected_attempt_id", sa.String(36), unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def downgrade():
    """Prevent losing the binding or the guard against a second failover on a live Run."""
    if op.get_bind().execute(sa.text("SELECT 1 FROM llm_run_model_routes LIMIT 1")).first():
        raise RuntimeError("Export and clear Run model routes before downgrade")
    op.drop_table("llm_run_model_routes")
