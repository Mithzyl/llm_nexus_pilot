"""Delegate application keys to Nexus accounts without converting existing credentials."""

import sqlalchemy as sa
from alembic import op

revision = "20261223_0054"
down_revision = "20261223_0053"
branch_labels = None
depends_on = None


def upgrade():
    """No implicit owners or access to the deep interface. Preserve every previous credential."""
    op.add_column("application_access_policies", sa.Column("delegated_interfaces", sa.JSON))
    op.create_table(
        "application_members",
        sa.Column(
            "application_id",
            sa.String(64),
            sa.ForeignKey("application_access_policies.application_id"),
            primary_key=True,
        ),
        sa.Column(
            "user_id", sa.String(128), sa.ForeignKey("users.user_id"), primary_key=True, index=True
        ),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("granted_by", sa.String(128), sa.ForeignKey("users.user_id")),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "role IN ('owner','developer','viewer')", name="ck_application_member_role"
        ),
    )
    op.create_table(
        "application_key_issuances",
        sa.Column(
            "key_id", sa.String(36), sa.ForeignKey("application_api_keys.key_id"), primary_key=True
        ),
        sa.Column("issued_by", sa.String(128), sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("environment", sa.String(16), nullable=False),
        sa.Column(
            "rotated_from_key_id",
            sa.String(36),
            sa.ForeignKey("application_api_keys.key_id"),
            index=True,
        ),
        sa.UniqueConstraint("issued_by", "request_id", name="uq_application_issuer_request"),
        sa.CheckConstraint(
            "environment IN ('production','development')", name="ck_application_key_environment"
        ),
    )


def downgrade():
    """Refuse to discard delegation decisions, grant history, or credential ownership details."""
    connection = op.get_bind()
    for table in ("application_key_issuances", "application_members"):
        if connection.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
            raise RuntimeError("Export application delegation records before downgrade")
    if connection.execute(
        sa.text(
            "SELECT 1 FROM application_access_policies "
            "WHERE delegated_interfaces IS NOT NULL LIMIT 1"
        )
    ).first():
        raise RuntimeError("Export application delegation policies before downgrade")
    op.drop_table("application_key_issuances")
    op.drop_table("application_members")
    op.drop_column("application_access_policies", "delegated_interfaces")
