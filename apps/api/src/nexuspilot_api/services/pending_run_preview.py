"""Project historical pending Runs from ledger metadata. No recovery, writes or body reads."""

from datetime import UTC, timedelta
from typing import Literal

from sqlalchemy import and_, case, exists, func, or_, select

from nexuspilot_api.features.identity.models.applications import RunApplicationContext
from nexuspilot_api.features.identity.models.platform_access import RunApiAccess
from nexuspilot_api.models import (
    ApplicationResponseExecution,
    AttemptStatus,
    LlmAgentWorkflowExecution,
    LlmMessage,
    LlmModelAttempt,
    LlmModelResponseEvent,
    LlmModelToolCall,
    LlmRun,
    LlmTask,
    MessageRole,
    RunStatus,
)
from nexuspilot_api.models.operations import StandardExecution
from nexuspilot_api.models.quick_response import QuickResponseExecution
from nexuspilot_api.models.user_interactions import UserInteraction

PreviewCategory = Literal["general", "operations_summary", "other"]
PreviewDecision = Literal["completed", "failed", "manual", "unknown", "excluded"]
REASONS = {
    "completed": ("generation_completed", "chat_completed"),
    "failed": ("generation_failed", "generation_timeout", "chat_failed"),
    "unknown": ("unknown_outcome",),
    "excluded": ("managed", "active_attempt", "active_tool", "recent_activity"),
    "manual": ("no_attempt", "conflicting_evidence", "insufficient_evidence"),
}


def _pending(cutoff, category, run_id):
    """Filter before aggregation; labels are display-only and never a basis for recovery."""
    r = LlmRun
    kind = case(
        (r.run_type == "general", "general"),
        (r.run_type == "operations_summary", "operations_summary"),
        else_="other",
    )
    managed = or_(
        *(
            exists().where(table.run_id == r.run_id)
            for table in (
                LlmTask,
                LlmAgentWorkflowExecution,
                QuickResponseExecution,
                StandardExecution,
                RunApplicationContext,
                ApplicationResponseExecution,
                UserInteraction,
            )
        ),
        exists().where(RunApiAccess.run_id == r.run_id, RunApiAccess.interface != "personal"),
    )
    query = select(
        r.run_id,
        r.created_at,
        r.updated_at,
        r.session_id,
        kind.label("category"),
        managed.label("managed"),
        or_(r.started_at.is_not(None), r.completed_at.is_not(None)).label("inconsistent"),
    ).where(r.status == RunStatus.PENDING, r.created_at <= cutoff)
    if category:
        query = query.where(kind == category)
    if run_id:
        query = query.where(r.run_id == run_id)
    return query.cte("pending")


def _any(condition):
    """Use a portable numeric aggregate for SQLite and MySQL; NULL means no child rows."""
    return func.max(case((condition, 1), else_=0))


def _evidence(pending, cutoff):
    """Aggregate attempts, tools and terminal events separately so fan-out cannot inflate counts."""
    p, a, t, e, m = pending.c, LlmModelAttempt, LlmModelToolCall, LlmModelResponseEvent, LlmMessage
    calls = (
        select(
            a.run_id,
            func.count().label("attempts"),
            func.max(a.completed_at).label("end_at"),
            _any(a.status == AttemptStatus.STARTED).label("active"),
            _any(a.status == AttemptStatus.OUTCOME_UNKNOWN).label("unknown"),
            _any(a.status != AttemptStatus.COMPLETED).label("not_completed"),
            _any(a.status == AttemptStatus.FAILED).label("failed"),
            _any(a.status == AttemptStatus.TIMED_OUT).label("timed_out"),
            _any(a.request_type != "generation").label("not_generation"),
            _any(a.request_type.not_in(("stream", "file_tool_round"))).label("not_chat"),
            _any(a.raw_response_uri.is_(None)).label("missing_response"),
            _any(
                or_(a.completed_at.is_(None), a.completed_at < a.started_at, a.task_id.is_not(None))
            ).label("inconsistent"),
            _any(a.estimated_cost.is_(None)).label("cost_unknown"),
            _any(or_(a.input_tokens.is_(None), a.output_tokens.is_(None))).label("usage_unknown"),
        )
        .join(pending, p.run_id == a.run_id)
        .group_by(a.run_id)
        .cte("calls")
    )
    tools = (
        select(
            a.run_id,
            func.count().label("tools"),
            _any(
                or_(
                    t.completed_at.is_(None),
                    t.status.not_in(
                        (
                            "completed",
                            "failed",
                            "timed_out",
                            "cancelled",
                            "permission_denied",
                            "outcome_unknown",
                        )
                    ),
                )
            ).label("active"),
            _any(t.status == "outcome_unknown").label("unknown"),
            _any(t.completed_at > cutoff).label("recent"),
        )
        .select_from(a)
        .join(pending, p.run_id == a.run_id)
        .join(t, t.attempt_id == a.attempt_id)
        .group_by(a.run_id)
        .cte("tools")
    )
    final = e.event_type.in_(("response.completed", "response.failed"))
    terminal = (
        select(
            a.run_id,
            func.count(case((final, 1))).label("terminals"),
            func.max(case((final, e.event_type))).label("event"),
            func.max(case((final, e.occurred_at))).label("terminal_at"),
            func.max(case((final, e.event_sequence))).label("terminal_seq"),
            func.max(e.event_sequence).label("last_seq"),
            func.count(e.attempt_id.distinct()).label("streams"),
            _any(e.occurred_at > cutoff).label("recent"),
        )
        .select_from(a)
        .join(pending, p.run_id == a.run_id)
        .join(e, e.attempt_id == a.attempt_id)
        .group_by(a.run_id)
        .cte("terminal")
    )
    messages = (
        select(
            m.run_id,
            _any(m.role == MessageRole.USER).label("user_message"),
            _any(m.role == MessageRole.ASSISTANT).label("reply"),
            _any(or_(p.session_id.is_(None), m.session_id != p.session_id)).label("unrelated"),
            _any(m.created_at > cutoff).label("recent"),
        )
        .join(pending, p.run_id == m.run_id)
        .group_by(m.run_id)
        .cte("messages")
    )
    c, tool, evt, msg = calls.c, tools.c, terminal.c, messages.c
    return (
        select(
            p.run_id,
            p.category,
            p.created_at,
            p.managed,
            p.session_id.is_not(None).label("session_bound"),
            func.coalesce(c.attempts, 0).label("attempt_count"),
            func.coalesce(tool.tools, 0).label("tool_count"),
            (msg.user_message == 1).label("has_user_message"),
            (msg.reply == 1).label("has_reply"),
            func.coalesce(c.cost_unknown, 1).label("cost_unknown"),
            func.coalesce(c.usage_unknown, 1).label("usage_unknown"),
            c.end_at.label("last_attempt_ended_at"),
            case((evt.terminals == 1, evt.event)).label("terminal_event"),
            _reason(p, c, tool, evt, msg, cutoff).label("reason"),
        )
        .select_from(pending)
        .outerjoin(calls, c.run_id == p.run_id)
        .outerjoin(tools, tool.run_id == p.run_id)
        .outerjoin(terminal, evt.run_id == p.run_id)
        .outerjoin(messages, msg.run_id == p.run_id)
        .cte("facts")
    )


def _reason(p, c, tool, evt, msg, cutoff):
    """Prefer whole-turn facts to intermediate successes and leave ambiguity unresolved."""
    single = and_(
        p.session_id.is_(None),
        c.attempts == 1,
        c.not_generation == 0,
        tool.run_id.is_(None),
        msg.run_id.is_(None),
        evt.run_id.is_(None),
    )
    chat = and_(
        p.session_id.is_not(None), msg.user_message == 1, c.not_chat == 0, evt.terminals == 1
    )
    return case(
        (p.managed, "managed"),
        (c.active == 1, "active_attempt"),
        (tool.active == 1, "active_tool"),
        (or_(c.unknown == 1, tool.unknown == 1), "unknown_outcome"),
        (
            or_(
                p.updated_at > cutoff,
                c.end_at > cutoff,
                tool.recent == 1,
                msg.recent == 1,
                evt.recent == 1,
            ),
            "recent_activity",
        ),
        (
            or_(
                p.inconsistent,
                c.inconsistent == 1,
                msg.unrelated == 1,
                evt.terminals > 1,
                # A whole-turn file stream records events on its first attempt. Never compare
                # sequence numbers across streams or ignore activity after a terminal event.
                evt.streams > 1,
                evt.terminal_seq < evt.last_seq,
                evt.terminal_at < c.end_at,
                and_(msg.reply == 1, evt.event == "response.failed"),
            ),
            "conflicting_evidence",
        ),
        (c.run_id.is_(None), "no_attempt"),
        (and_(single, c.not_completed == 0, c.missing_response == 0), "generation_completed"),
        (and_(single, c.failed == 1), "generation_failed"),
        (and_(single, c.timed_out == 1), "generation_timeout"),
        (
            and_(
                chat,
                evt.event == "response.completed",
                msg.reply == 1,
                c.not_completed == 0,
                c.missing_response == 0,
            ),
            "chat_completed",
        ),
        (and_(chat, evt.event == "response.failed", msg.reply == 0), "chat_failed"),
        else_="insufficient_evidence",
    )


async def pending_run_preview(db, *, category, decision, run_id, min_age_hours, offset, limit):
    """Count by reason before paging. Recommendations never authorize state changes."""
    now = await db.scalar(select(func.current_timestamp()))
    cutoff = now - timedelta(hours=min_age_hours)
    facts = _evidence(_pending(cutoff, category, run_id), cutoff)
    grouped = await db.execute(select(facts.c.reason, func.count()).group_by(facts.c.reason))
    totals = dict(grouped.all())
    counts = {
        key: sum(totals.get(reason, 0) for reason in reasons) for key, reasons in REASONS.items()
    }
    query = select(facts).order_by(facts.c.created_at.desc(), facts.c.run_id.desc())
    if decision:
        query = query.where(facts.c.reason.in_(REASONS[decision]))
    rows = (await db.execute(query.offset(offset).limit(limit + 1))).mappings().all()
    items = []
    for row in rows[:limit]:
        item = dict(row)
        label = next(k for k, v in REASONS.items() if row["reason"] in v)
        item["decision"] = label
        item["proposed_status"] = label if label in ("completed", "failed") else None
        for key in ("cost_unknown", "usage_unknown", "has_reply", "has_user_message"):
            item[key] = bool(item[key])
        for key in ("created_at", "last_attempt_ended_at"):
            if item[key]:
                item[key] = item[key].replace(tzinfo=UTC)
        items.append(item)
    return {
        "observed_at": now.replace(tzinfo=UTC),
        "created_before": cutoff.replace(tzinfo=UTC),
        "counts": counts,
        "items": items,
        "has_more": len(rows) > limit,
    }
