import assert from "node:assert/strict";
import test from "node:test";

import {
  conversationPath,
  isPersistedSubmissionTerminal,
  resolveWorkspaceRoute,
  resolveWorkspacePath,
  runPath,
  terminalConversationNavigationTarget,
  workspaceRouteKey,
} from "../lib/routes";

/** A failed first Agent turn has a durable workflow even with no assistant message. */
test("restores only terminal facts belonging to the submitted turn and visible session", () => {
  const submitted = {run_id: "run-1", session_id: "session-1"};
  const workflow = {run_id: submitted.run_id, workflow_execution_id: "workflow-1"};
  for (const status of ["failed", "cancelled", "outcome_unknown", "completed"] as const) {
    const ready = isPersistedSubmissionTerminal(submitted, {...workflow, status});
    assert.equal(terminalConversationNavigationTarget({kind: "home"}, "session-1", ready),
      "/c/session-1");
  }
  for (const status of ["running", "waiting_for_input", "pending"] as const) {
    assert.equal(isPersistedSubmissionTerminal(submitted, {...workflow, status}), false);
  }
  assert.equal(isPersistedSubmissionTerminal(submitted, {...submitted, status: "failed"}), true);
  assert.equal(isPersistedSubmissionTerminal(submitted, {...submitted, status: "cancel_requested"}), false);
  assert.equal(isPersistedSubmissionTerminal(submitted, {...workflow, run_id: "other", status: "failed"}), false);
  assert.equal(isPersistedSubmissionTerminal(submitted, {...submitted, session_id: "other", status: "failed"}), false);
  assert.equal(terminalConversationNavigationTarget({kind: "conversation", sessionId: "other"},
    "session-1", true), null);
});

// Native history updates change the pathname, not the original dynamic route params.
test("resolves conversation switches and home from the current pathname", () => {
  assert.deepEqual(resolveWorkspacePath("/c/second"), { kind: "conversation", sessionId: "second" });
  assert.deepEqual(resolveWorkspacePath("/runs/run-1"), { kind: "run", runId: "run-1" });
  assert.deepEqual(resolveWorkspacePath("/"), { kind: "home" });
  assert.deepEqual(resolveWorkspacePath("/c/a%20b"), { kind: "conversation", sessionId: "a b" });
  assert.deepEqual(resolveWorkspacePath("/c/%"), { kind: "home" });
});

test("resolves home, conversation, and run routes from App Router params", () => {
  assert.deepEqual(resolveWorkspaceRoute({}), { kind: "home" });
  assert.deepEqual(resolveWorkspaceRoute({ sessionId: "session-1" }), {
    kind: "conversation",
    sessionId: "session-1",
  });
  assert.deepEqual(resolveWorkspaceRoute({ runId: "run-1" }), {
    kind: "run",
    runId: "run-1",
  });
  assert.deepEqual(resolveWorkspaceRoute({ sessionId: ["invalid"] }), { kind: "home" });
});

test("builds encoded stable URLs and keys for navigation deduplication", () => {
  assert.equal(conversationPath("session/with space"), "/c/session%2Fwith%20space");
  assert.equal(runPath("run/with space"), "/runs/run%2Fwith%20space");
  assert.equal(
    workspaceRouteKey({ kind: "conversation", sessionId: "session-1" }),
    "conversation:session-1",
  );
  assert.equal(workspaceRouteKey({ kind: "run", runId: "run-1" }), "run:run-1");
});

test("defers a new conversation route until the first submission is terminal", () => {
  assert.equal(
    terminalConversationNavigationTarget({ kind: "home" }, "session-1", false),
    null,
  );
  assert.equal(
    terminalConversationNavigationTarget({ kind: "home" }, "session-1", true),
    "/c/session-1",
  );
  assert.equal(
    terminalConversationNavigationTarget(
      { kind: "conversation", sessionId: "session-1" },
      "session-1",
      true,
    ),
    null,
  );
});
