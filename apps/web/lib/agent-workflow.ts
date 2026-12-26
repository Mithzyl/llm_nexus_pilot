import type {
  AgentModelBinding,
  AgentWorkflowCreate,
  AgentWorkflowEvent,
  AgentWorkflowNodeActivitySummary,
  ProviderName,
} from "./types";

/** Create the general loop while retaining selected model, review policy and request identity. */
export function createGeneralAgentWorkflowRequest(options: {
  binding: AgentModelBinding;
  reviewPolicy: AgentWorkflowCreate["review_policy"];
  maxParallelAgents: 1 | 2;
  idempotencyKey: string;
  reasoning?: AgentWorkflowCreate["reasoning"];
}): AgentWorkflowCreate {
  return {
    workflow_name: "general_agent",
    workflow_version: "1.0.0",
    execution_profile: "general_tools_v1",
    idempotency_key: options.idempotencyKey,
    role_bindings: {
      controller: options.binding,
      planner: options.binding,
      ...(options.reviewPolicy === "never" ? {} : { reviewer: options.binding }),
    },
    reasoning: options.reasoning,
    review_policy: options.reviewPolicy,
    max_nodes: 32,
    max_model_calls: 0,
    max_parallel_agents: options.maxParallelAgents,
    wall_time_limit_ms: 600_000,
    stream: true,
  };
}

const TERMINAL_WORKFLOW_EVENTS = new Set([
  "agent.workflow.completed",
  "agent.workflow.failed",
  "agent.workflow.cancelled",
  "agent.workflow.outcome_unknown",
]);
const WORKFLOW_EVENT_TYPES = new Set([
  "agent.workflow.started",
  "agent.answer.delta",
  "agent.draft.continuation.requested",
  "agent.workflow.completed",
  "agent.workflow.failed",
  "agent.workflow.cancelled",
  "agent.workflow.outcome_unknown",
  "agent.node.started",
  "agent.node.completed",
  "agent.node.progress",
  "agent.node.failed",
  "agent.node.cancelled",
  "agent.node.outcome_unknown",
  "agent.node.output_repair.requested",
  "agent.node.output_repair.completed",
  "agent.workflow.refinement.requested",
  "agent.delegation.revision.requested",
  "agent.workflow.refinement.skipped",
  "agent.controller.plan_repair.requested",
  "agent.controller.plan_repair.completed",
  "agent.controller.plan_repair.skipped",
]);
const WORKFLOW_STATUSES = new Set([
  "pending",
  "running",
  "waiting_for_input",
  "completed",
  "failed",
  "cancelled",
  "outcome_unknown",
]);
const NODE_STATUSES = new Set([
  "pending",
  "running",
  "completed",
  "skipped",
  "blocked",
  "failed",
  "cancelled",
  "outcome_unknown",
]);

export type AgentWorkflowEventState = {
  events: AgentWorkflowEvent[];
  draft?: { id: string; text: string };
  lastSequence: number;
  hasGap: boolean;
};

/** Validate the versioned public activity carried by a node snapshot or event. */
export function isAgentWorkflowNodeActivitySummary(
  value: unknown,
): value is AgentWorkflowNodeActivitySummary {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const activity = value as Partial<AgentWorkflowNodeActivitySummary>;
  return (
    activity.schema_version === "node_activity_summary.v1" &&
    typeof activity.phase === "string" &&
    ["running", "completed", "failed", "cancelled", "outcome_unknown"].includes(
      activity.phase,
    ) &&
    typeof activity.text === "string" &&
    activity.text.length >= 1 &&
    activity.text.length <= 240 &&
    typeof activity.source === "string" &&
    ["deterministic_input", "typed_output", "error_contract"].includes(activity.source)
  );
}

/** Select prompted JSON when the registered provider does not expose native JSON Schema. */
export function agentStructuredOutputMode(
  provider: ProviderName,
): "native_schema" | "prompted_json" {
  return provider === "deepseek" || provider === "strata" || provider === "opencode"
    ? "prompted_json" : "native_schema";
}

/** Validate one persisted Agent Workflow SSE block and reject mismatched projections. */
export function parseAgentWorkflowSseBlock(block: string): AgentWorkflowEvent | null {
  const eventName = block.match(/^event:\s*(.+)$/m)?.[1];
  const eventId = block.match(/^id:\s*(.+)$/m)?.[1];
  const data = block.match(/^data:\s*(.+)$/m)?.[1];
  if (!eventName || !data) return null;

  try {
    const payload = JSON.parse(data) as Partial<AgentWorkflowEvent>;
    if (
      typeof payload.event_sequence !== "number" ||
      typeof payload.event_id !== "string" ||
      typeof payload.workflow_execution_id !== "string" ||
      typeof payload.run_id !== "string" ||
      (payload.node_execution_id !== null && typeof payload.node_execution_id !== "string") ||
      typeof payload.event_type !== "string" ||
      !WORKFLOW_EVENT_TYPES.has(payload.event_type) ||
      payload.event_type !== eventName ||
      typeof payload.workflow_status !== "string" ||
      !WORKFLOW_STATUSES.has(payload.workflow_status) ||
      (payload.node_status !== null &&
        (typeof payload.node_status !== "string" || !NODE_STATUSES.has(payload.node_status))) ||
      typeof payload.public_summary !== "string" ||
      typeof payload.occurred_at !== "string" ||
      !payload.public_payload ||
      typeof payload.public_payload !== "object" ||
      Array.isArray(payload.public_payload) ||
      ("activity" in payload.public_payload &&
        !isAgentWorkflowNodeActivitySummary(payload.public_payload.activity)) ||
      (payload.trace_id !== null && typeof payload.trace_id !== "string") ||
      (eventId !== undefined && Number(eventId) !== payload.event_sequence)
    ) {
      return null;
    }
    return payload as AgentWorkflowEvent;
  } catch {
    return null;
  }
}

/** Track the public draft separately from activity history and never join distinct generations. */
export function appendAgentWorkflowEvent(
  state: AgentWorkflowEventState,
  event: AgentWorkflowEvent,
): AgentWorkflowEventState {
  if (event.event_sequence <= state.lastSequence) return state;
  const hasGap = state.hasGap || event.event_sequence > state.lastSequence + 1;
  const fragment = event.event_type === "agent.answer.delta";
  const { draft_id: id, text_delta: text, node_key: node } = event.public_payload;
  let draft = state.draft;
  if (hasGap || TERMINAL_WORKFLOW_EVENTS.has(event.event_type) ||
      event.event_type === "agent.workflow.refinement.requested" ||
      event.event_type === "agent.draft.continuation.requested" ||
      (node === "general_agent" && ["agent.node.started", "agent.node.progress"].includes(event.event_type))) {
    draft = undefined;
  } else if (fragment && event.workflow_status === "running" && typeof id === "string" && id && typeof text === "string") {
    draft = {id, text: (draft?.id === id ? draft.text : "") + text};
  }
  return {
    events: fragment ? state.events : [...state.events, event],
    draft,
    lastSequence: event.event_sequence,
    hasGap,
  };
}

/** Read finite pages from the committed cursor; retry a broken live sequence from the start. */
export async function catchUpAgentEvents(
  workflowId: string,
  previous: AgentWorkflowEventState,
  load: (after: number) => Promise<Response>,
): Promise<AgentWorkflowEventState> {
  let next = previous.hasGap ? {events: [], lastSequence: 0, hasGap: false} : previous;
  while (true) {
    const after = next.lastSequence;
    await readAgentWorkflowEventStream(await load(after), event => {
      if (event.workflow_execution_id !== workflowId) throw new Error("工作流事件归属不一致。");
      next = appendAgentWorkflowEvent(next, event);
    }, {requireTerminalEvent: false});
    // The workflow replay API returns at most 1,000 events, not a live subscription.
    if (next.lastSequence - after < 1000 || next.hasGap) return next;
  }
}

/** Read live or finite Agent Workflow SSE without treating replay EOF as completion. */
export async function readAgentWorkflowEventStream(
  response: Response,
  onEvent: (event: AgentWorkflowEvent) => Promise<void> | void,
  options: { requireTerminalEvent: boolean },
): Promise<void> {
  if (!response.body) throw new Error("Agent Workflow 响应没有可读取的流。");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const seenSequences = new Set<number>();
  let buffer = "";
  let hasTerminalEvent = false;

  while (true) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done });
    const blocks = buffer.split("\n\n");
    buffer = done ? "" : blocks.pop() ?? "";

    for (const block of blocks) {
      const event = parseAgentWorkflowSseBlock(block);
      if (!event || seenSequences.has(event.event_sequence)) continue;
      seenSequences.add(event.event_sequence);
      if (TERMINAL_WORKFLOW_EVENTS.has(event.event_type)) hasTerminalEvent = true;
      await onEvent(event);
    }
    if (done) {
      if (options.requireTerminalEvent && !hasTerminalEvent) {
        throw new Error("Agent Workflow SSE 流在收到终止事件前结束。");
      }
      return;
    }
  }
}
