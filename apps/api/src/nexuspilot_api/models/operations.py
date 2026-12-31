"""Durable evidence for one-shot HTTP executions and independent Worker liveness."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from nexuspilot_api.models.base import Base


class StandardExecution(Base):
    """Fence one HTTP execution and its current physical attempt; never acquire it twice."""

    __tablename__ = "standard_executions"
    __table_args__ = (Index("ix_standard_expiry", "closed_at", "expires_at"),)
    run_id: Mapped[str] = mapped_column(ForeignKey("llm_runs.run_id"), primary_key=True)
    entry_point: Mapped[str] = mapped_column(String(16), server_default="standard")
    owner: Mapped[str] = mapped_column(String(36))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempt_id: Mapped[str | None] = mapped_column(String(36))
    dispatch_permitted: Mapped[bool] = mapped_column(default=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    interruption: Mapped[str | None] = mapped_column(String(40))


class WorkerHeartbeat(Base):
    """An independent process pulse is not authority over any individual job."""

    __tablename__ = "worker_heartbeats"
    owner: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
