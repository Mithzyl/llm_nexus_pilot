"""Provision application credentials and Run ownership without changing existing principals."""

import sqlalchemy as sa
from alembic import op

revision = "20261223_0053"
down_revision = "20261105_0052"
branch_labels = None
depends_on = None


def upgrade():
    """Create empty policy, credential, attribution and per-attempt reservation records."""
    op.create_table(
        "application_access_policies",
        sa.Column(
            "application_id",
            sa.String(64),
            sa.ForeignKey("applications.application_id"),
            primary_key=True,
        ),
        sa.Column(
            "service_user_id",
            sa.String(128),
            sa.ForeignKey("users.user_id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("models", sa.JSON, nullable=False),
        sa.Column("token_limit", sa.BigInteger),
        sa.Column("requests_per_minute", sa.Integer),
        sa.Column("legacy_enabled", sa.Boolean, nullable=False),
        sa.Column("public_ai_enabled", sa.Boolean, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "application_api_keys",
        sa.Column("key_id", sa.String(36), primary_key=True),
        sa.Column(
            "application_id",
            sa.String(64),
            sa.ForeignKey("application_access_policies.application_id"),
            nullable=False,
            index=True,
        ),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("verifier", sa.String(64), nullable=False),
        sa.Column("masked_key", sa.String(80), nullable=False),
        sa.Column("interfaces", sa.JSON, nullable=False),
        sa.Column("scopes", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "run_api_access",
        sa.Column("run_id", sa.String(36), sa.ForeignKey("llm_runs.run_id"), primary_key=True),
        sa.Column("interface", sa.String(24), nullable=False),
        sa.Column(
            "application_id",
            sa.String(64),
            sa.ForeignKey("applications.application_id"),
            index=True,
        ),
        sa.Column("owner_id", sa.String(128), sa.ForeignKey("users.user_id"), nullable=False),
        sa.Column("key_id", sa.String(36), index=True),
        sa.Column("policy_version", sa.Integer),
        sa.Column("models", sa.JSON),
        sa.Column("tool_versions", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "application_token_reservations",
        sa.Column(
            "attempt_id", sa.String(36), sa.ForeignKey("llm_attempts.attempt_id"), primary_key=True
        ),
        sa.Column("tokens", sa.BigInteger, nullable=False),
    )


def downgrade():
    """Never discard issued credentials, authorization history or reservations on rollback."""
    tables = (
        "application_token_reservations",
        "run_api_access",
        "application_api_keys",
        "application_access_policies",
    )
    for table in tables:
        if op.get_bind().execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
            raise RuntimeError("Export application access records before downgrade")
    for table in tables:
        op.drop_table(table)
