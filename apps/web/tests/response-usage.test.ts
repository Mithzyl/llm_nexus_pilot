import assert from "node:assert/strict";
import test from "node:test";
import { quickModelCallCount, quickResponseUsageFromRun } from "../lib/response-usage";
import type { ModelAttempt, Run, RunDetail } from "../lib/types";

/** Count model invocations across tools, without counting transport retries or leaking another run. */
test("quick response counts each recorded attempt, not just its root or HTTP retries", () => {
  const run = { run_id: "history", attempts_has_more: false, attempts: [
    { attempt_id: "a", status: "completed", retry_count: 2 },
    { attempt_id: "b", status: "cancelled", retry_count: 0 },
  ] } as RunDetail;
  assert.equal(quickModelCallCount(run, { runId: "active", count: 5 }), "2");
  assert.equal(quickModelCallCount({ ...run, attempts: [] }), "0");
  assert.equal(quickModelCallCount(null), "—");
  assert.equal(quickModelCallCount({ ...run, attempts_has_more: true }), "2+");
  assert.equal(quickModelCallCount({ ...run, attempts_has_more: true, model_attempt_count: 116 }), "116");
});

/** A stream has no full Run snapshot yet; only count observations for that submission. */
test("live quick counts stay with their Run and defer to its saved detail", () => {
  const run = { run_id: "current" } as Run;
  const observed = { runId: "current", count: 2 };
  assert.equal(quickModelCallCount(run, observed), "2");
  assert.equal(quickModelCallCount(run, { runId: "other", count: 3 }), "—");
  const snapshot: RunDetail = {
    ...run, tasks: [], artifacts: [], attempts: [{ attempt_id: "a" } as ModelAttempt],
    tasks_has_more: false, artifacts_has_more: false, attempts_has_more: true, model_attempt_count: 3,
  };
  assert.equal(quickModelCallCount(snapshot, observed), "3");
});

/** Reloaded multi-round responses sum real calls without turning missing accounting into zero. */
test("restores file-tool totals and preserves partial or unknown usage", () => {
  const attempt = { request_type: "file_tool_round", run_id: "run", task_id: null,
    status: "completed", input_tokens: 30, output_tokens: 10, estimated_cost: "0.01",
  } as ModelAttempt;
  const run = { run_id: "run", attempts_has_more: false, cost_used: "0.03",
    attempts: [attempt, attempt, attempt],
  } as RunDetail;
  assert.deepEqual(quickResponseUsageFromRun(run), { input: 90, output: 30, cost: "0.03" });
  assert.deepEqual(quickResponseUsageFromRun({ ...run, attempts_has_more: true }), {
    input: null, output: null, cost: "—",
  });
  assert.equal(quickResponseUsageFromRun({ ...run, attempts: [
    attempt, { ...attempt, input_tokens: null },
  ] }).input, null);
});
