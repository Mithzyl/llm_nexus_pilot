"""Observe independent workers even when they have no jobs. Never grant execution rights."""

import asyncio
import logging
from contextlib import asynccontextmanager

from sqlalchemy import func, update

from nexuspilot_api.models.operations import WorkerHeartbeat

PULSE_SECONDS = 10
FRESH_SECONDS = 3 * PULSE_SECONDS
logger = logging.getLogger(__name__)


@asynccontextmanager
async def worker_heartbeat(factory, owner):
    """Report this process from startup to clean shutdown, independently of job transactions."""
    async with factory() as db:
        db.add(WorkerHeartbeat(owner=owner, last_seen_at=func.current_timestamp()))
        await db.commit()

    async def publish(*, stopped=False):
        """An interrupted pulse must age out, not claim that a process stopped gracefully."""
        try:
            async with factory() as db:
                column = "stopped_at" if stopped else "last_seen_at"
                await db.execute(
                    update(WorkerHeartbeat)
                    .where(WorkerHeartbeat.owner == owner)
                    .values({column: func.current_timestamp()})
                )
                await db.commit()
        except Exception:
            logger.warning("Worker liveness could not be recorded")

    async def report():
        """Continue reporting during both idle polling and long-running jobs."""
        while True:
            await asyncio.sleep(PULSE_SECONDS)
            await publish()

    pulse = asyncio.create_task(report())
    try:
        yield
    finally:
        pulse.cancel()
        await asyncio.gather(pulse, return_exceptions=True)
        await publish(stopped=True)
