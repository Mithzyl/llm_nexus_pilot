import assert from "node:assert/strict";
import test from "node:test";

import {
  agentStructuredOutputMode,
  createGeneralAgentWorkflowRequest,
  appendAgentWorkflowEvent,
  catchUpAgentEvents,
  parseAgentWorkflowSseBlock,
  readAgentWorkflowEventStream,
} from "../lib/agent-workflow";
import type { AgentWorkflowEvent } from "../lib/types";

for (const reviewPolicy of ["always", "on_verification_failure", "never"] as const) {
  test(`creates the general loop and preserves ${reviewPolicy} review selection`, () => {
    const binding = { provider: "strata" as const, model: "chosen-model" };
    const result = createGeneralAgentWorkflowRequest({
      binding, reviewPolicy, maxParallelAgents: 2, idempotencyKey: "request-once",
      reasoning: { enabled: true, effort: "medium" },
    });
    assert.equal(result.workflow_name, "general_agent");
    assert.equal(result.workflow_version, "1.0.0");
    assert.equal(result.execution_profile, "general_tools_v1");
    assert.deepEqual(result.role_bindings.controller, binding);
    assert.deepEqual(result.role_bindings.planner, binding);
    assert.equal("reviewer" in result.role_bindings, reviewPolicy !== "never");
    assert.equal(result.review_policy, reviewPolicy);
    assert.equal(result.idempotency_key, "request-once");
    assert.equal(result.max_model_calls, 0);
    assert.equal(result.max_parallel_agents, 2);
    assert.equal("max_workflow_rounds" in result, false);
    assert.deepEqual(result.reasoning, { enabled: true, effort: "medium" });
  });
}

/** Build one complete workflow event for sequence and stream tests. */
function workflowEvent(
  sequence: number,
  eventType: AgentWorkflowEvent["event_type"] = "agent.node.started",
): AgentWorkflowEvent {
  return {
    event_id: `event-${sequence}`,
    event_sequence: sequence,
    workflow_execution_id: "workflow-1",
    run_id: "run-1",
    node_execution_id: eventType.startsWith("agent.node") ? `node-${sequence}` : null,
    event_type: eventType,
    workflow_status: eventType === "agent.workflow.completed" ? "completed" : "running",
    node_status: eventType.startsWith("agent.node") ? "running" : null,
    occurred_at: "2026-08-10T00:00:00Z",
    public_summary: `event ${sequence}`,
    public_payload: {},
    trace_id: null,
  };
}

/** Keep repair and refinement events in sequence without treating them as workflow termination. */
test("accepts repair and refinement events without losing the event cursor", () => {
  const types = [
    "agent.node.output_repair.requested", "agent.node.output_repair.completed",
    "agent.workflow.refinement.requested", "agent.workflow.refinement.skipped",
    "agent.delegation.revision.requested",
    "agent.controller.plan_repair.requested", "agent.controller.plan_repair.completed",
    "agent.controller.plan_repair.skipped",
  ] as AgentWorkflowEvent["event_type"][];
  for (const type of types) {
    const event = workflowEvent(7, type);
    assert.deepEqual(parseAgentWorkflowSseBlock(
      `id: 7\nevent: ${type}\ndata: ${JSON.stringify(event)}`,
    ), event);
  }
});

test("parses the persisted workflow event rather than the Responses SSE shape", () => {
  const event = workflowEvent(4, "agent.node.completed");
  const parsed = parseAgentWorkflowSseBlock(
    `id: 4\nevent: agent.node.completed\ndata: ${JSON.stringify(event)}`,
  );
  assert.deepEqual(parsed, event);
  assert.equal(parseAgentWorkflowSseBlock(`event: agent.node.completed\ndata: {}`), null);
  assert.equal(
    parseAgentWorkflowSseBlock(
      `id: 4\nevent: agent.node.future\ndata: ${JSON.stringify({ ...event, event_type: "agent.node.future" })}`,
    ),
    null,
  );
});

test("uses prompted JSON for DeepSeek and native schema for supported providers", () => {
  assert.equal(agentStructuredOutputMode("deepseek"), "prompted_json");
  assert.equal(agentStructuredOutputMode("strata"), "prompted_json");
  assert.equal(agentStructuredOutputMode("opencode"), "prompted_json");
  assert.equal(agentStructuredOutputMode("openai"), "native_schema");
});

/** Keep committed tool progress in the same ordered stream as node lifecycle events. */
test("accepts tool progress without treating the running node as completed", () => {
  const event = workflowEvent(5, "agent.node.progress");
  const parsed = parseAgentWorkflowSseBlock(
    `id: 5\nevent: agent.node.progress\ndata: ${JSON.stringify(event)}`,
  );
  assert.deepEqual(parsed, event);
  assert.equal(parsed?.node_status, "running");
});

test("deduplicates workflow events and reports sequence gaps without reordering facts", () => {
  const first = appendAgentWorkflowEvent(
    { events: [], lastSequence: 0, hasGap: false },
    workflowEvent(1),
  );
  const duplicate = appendAgentWorkflowEvent(first, workflowEvent(1));
  const gap = appendAgentWorkflowEvent(duplicate, workflowEvent(3));

  assert.equal(duplicate.events.length, 1);
  assert.equal(gap.events.length, 2);
  assert.equal(gap.lastSequence, 3);
  assert.equal(gap.hasGap, true);
  assert.deepEqual(gap.events.map((event) => event.event_sequence), [1, 3]);
});

/** Keep preview fragments separate from activities, revisions, private legacy events and final text. */
test("replays a single typed Agent draft with sequence deduplication and terminal precedence", () => {
  /** Parse a wire fragment just like the initial subscription or a reconnected observer. */
  function delta(sequence: number, draftId: string | undefined, text: string) {
    const event = {...workflowEvent(sequence, "agent.answer.delta"), node_execution_id: "node-1",
      public_payload: {draft_id: draftId, text_delta: text}};
    return parseAgentWorkflowSseBlock(`id: ${sequence}\nevent: agent.answer.delta\ndata: ${JSON.stringify(event)}`)!;
  }
  let state = appendAgentWorkflowEvent({events: [], lastSequence: 0, hasGap: false}, workflowEvent(1));
  state = appendAgentWorkflowEvent(state, delta(2, undefined, "private-old-json"));
  assert.equal(state.draft, undefined);
  for (const event of [delta(3, "r1", "A"), delta(3, "r1", "A"), delta(4, "r1", "B")]) {
    state = appendAgentWorkflowEvent(state, event);
  }
  assert.equal(state.draft?.text, "AB");
  assert.equal(state.events.length, 1);
  assert.equal(state.hasGap, false);
  state = appendAgentWorkflowEvent(state, delta(5, "r2", "订正"));
  assert.equal(state.draft?.text, "订正");
  state = appendAgentWorkflowEvent(state, workflowEvent(6, "agent.workflow.cancelled"));
  assert.equal(state.draft, undefined);
  assert.equal(state.lastSequence, 6);
});

/** A reconnect must exhaust a full first page and read through the last stored fragment. */
test("drains a long answer without inserting its 1001 deltas into the activity list", async () => {
  const cursors: number[] = [];
  const replay = await catchUpAgentEvents("workflow-1", {events: [], lastSequence: 0, hasGap: false}, async after => {
    cursors.push(after);
    const rows = Array.from({length: after === 0 ? 1000 : 1}, (_, index) => {
      const event = {...workflowEvent(after + index + 1, "agent.answer.delta"),
        node_execution_id: "main", public_payload: {draft_id: "main:1", text_delta: "文"}};
      return `id: ${event.event_sequence}\nevent: agent.answer.delta\ndata: ${JSON.stringify(event)}\n\n`;
    });
    return new Response(rows.join(""));
  });
  assert.deepEqual(cursors, [0, 1000]);
  assert.equal(replay.draft?.text, "文".repeat(1001));
  assert.equal(replay.events.length, 0);
});

test("requires a terminal workflow event for a live POST stream", async () => {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const event = workflowEvent(1, "agent.workflow.started");
      controller.enqueue(
        encoder.encode(`id: 1\nevent: ${event.event_type}\ndata: ${JSON.stringify(event)}\n\n`),
      );
      controller.close();
    },
  });

  await assert.rejects(
    readAgentWorkflowEventStream(new Response(body), () => undefined, {
      requireTerminalEvent: true,
    }),
    /终止事件前结束/,
  );
});

test("allows finite persisted replay to end without a terminal event", async () => {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const event = workflowEvent(2);
      controller.enqueue(
        encoder.encode(`id: 2\nevent: ${event.event_type}\ndata: ${JSON.stringify(event)}\n\n`),
      );
      controller.close();
    },
  });
  const sequences: number[] = [];

  await readAgentWorkflowEventStream(
    new Response(body),
    (event) => {
      sequences.push(event.event_sequence);
    },
    { requireTerminalEvent: false },
  );
  assert.deepEqual(sequences, [2]);
});
