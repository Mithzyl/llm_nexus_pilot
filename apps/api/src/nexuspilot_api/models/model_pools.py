"""Operator-managed model groups, independent of the active default and App credentials."""

from sqlalchemy import JSON, Boolean, CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from nexuspilot_api.models.base import Base, TimestampMixin


class LlmModelPool(TimestampMixin, Base):
    """A pool and all membership edits share one optimistic concurrency version."""

    __tablename__ = "llm_model_pools"
    __table_args__ = (CheckConstraint("version >= 1", name="ck_model_pool_version"),)

    pool_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    requirements_json: Mapped[dict] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(nullable=False)
    members: Mapped[list["LlmModelPoolMember"]] = relationship(
        cascade="all, delete-orphan", lazy="raise"
    )
    __mapper_args__ = {"version_id_col": version}


class LlmModelPoolMember(Base):
    """Bind a stable catalog identity to a priority and additional, never weaker, constraints."""

    __tablename__ = "llm_model_pool_members"
    __table_args__ = (
        CheckConstraint("priority BETWEEN 1 AND 10000", name="ck_pool_member_priority"),
        CheckConstraint("max_concurrency >= 1", name="ck_pool_member_capacity"),
    )

    pool_id: Mapped[str] = mapped_column(
        ForeignKey("llm_model_pools.pool_id", ondelete="CASCADE"), primary_key=True
    )
    model_id: Mapped[str] = mapped_column(
        ForeignKey("llm_models.model_id", ondelete="RESTRICT"), primary_key=True, index=True
    )
    priority: Mapped[int]
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    max_concurrency: Mapped[int | None]
    requirements_json: Mapped[dict] = mapped_column(JSON)


class LlmRunModelRoute(TimestampMixin, Base):
    """Keep one server-only routing decision per Run, including at most one safe rejection."""

    __tablename__ = "llm_run_model_routes"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("llm_runs.run_id", ondelete="CASCADE"), primary_key=True
    )
    pool_id: Mapped[str] = mapped_column(ForeignKey("llm_model_pools.pool_id"))
    pool_version: Mapped[int]
    entry_point: Mapped[str] = mapped_column(String(16))
    target: Mapped[str] = mapped_column(String(193))
    requirements_json: Mapped[dict] = mapped_column(JSON)
    decisions_json: Mapped[list] = mapped_column(JSON)
    rejected_attempt_id: Mapped[str | None] = mapped_column(String(36), unique=True)
