"""Add empty operator model pools without changing model selection or App grants."""

import sqlalchemy as sa
from alembic import op

revision = "20261226_0055"
down_revision = "20261223_0054"
branch_labels = None
depends_on = None


def upgrade():
    """Reference existing registrations and index the time-bounded passive health query."""
    op.create_table(
        "llm_model_pools",
        sa.Column("pool_id", sa.String(64), primary_key=True),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("requirements_json", sa.JSON, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("version >= 1", name="ck_model_pool_version"),
    )
    op.create_table(
        "llm_model_pool_members",
        sa.Column(
            "pool_id",
            sa.String(64),
            sa.ForeignKey("llm_model_pools.pool_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "model_id",
            sa.String(36),
            sa.ForeignKey("llm_models.model_id", ondelete="RESTRICT"),
            primary_key=True,
            index=True,
        ),
        sa.Column("priority", sa.Integer, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("max_concurrency", sa.Integer),
        sa.Column("requirements_json", sa.JSON, nullable=False),
        sa.CheckConstraint("priority BETWEEN 1 AND 10000", name="ck_pool_member_priority"),
        sa.CheckConstraint("max_concurrency >= 1", name="ck_pool_member_capacity"),
    )
    op.create_index(
        "ix_attempt_target_completed", "llm_attempts", ["provider", "model", "completed_at"]
    )


def downgrade():
    """Never silently discard a draft pool or any operator configuration."""
    if op.get_bind().execute(sa.text("SELECT 1 FROM llm_model_pools LIMIT 1")).first():
        raise RuntimeError("Export and clear model pools before downgrade")
    op.drop_index("ix_attempt_target_completed", table_name="llm_attempts")
    op.drop_table("llm_model_pool_members")
    op.drop_table("llm_model_pools")
