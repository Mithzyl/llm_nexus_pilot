"""Separate standard and standalone HTTP leases without claiming any historical Run."""

import sqlalchemy as sa
from alembic import op

revision = "20261230_0058"
down_revision = "20261229_0057"
branch_labels = None
depends_on = None


def upgrade():
    """Keep 0057 leases and older writers on their existing standard-only recovery rules."""
    op.add_column(
        "standard_executions",
        sa.Column("entry_point", sa.String(16), nullable=False, server_default="standard"),
    )


def downgrade():
    """Never erase the discriminator while any standalone ownership evidence depends on it."""
    if (
        op.get_bind()
        .execute(
            sa.text("SELECT 1 FROM standard_executions WHERE entry_point <> 'standard' LIMIT 1")
        )
        .first()
    ):
        raise RuntimeError("Standalone execution records require the entry point column")
    op.drop_column("standard_executions", "entry_point")
