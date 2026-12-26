import assert from "node:assert/strict";
import test from "node:test";
import { createGeneralAgentWorkflowRequest } from "../lib/agent-workflow";
import { completedSubmissionSessionId, reconcilePendingSubmissions, finishPendingSubmission, readPendingSubmissions, savePendingSubmission, quickResponseRequest,
  type PendingSubmission } from "../lib/pending-submissions";

/** A terminal turn discovered during home reload still identifies the conversation to display. */
test("home recovery retains the completed conversation without overriding pending work", () => {
  const records = ["older", "latest"].map(id => ({sessionId:id}) as PendingSubmission);
  assert.equal(completedSubmissionSessionId(records, []), "latest");
  assert.equal(completedSubmissionSessionId(records, [records[0]]), null);
  assert.equal(completedSubmissionSessionId([], []), null);
});

/** Reconcile exact turn keys, never the latest Run of a shared conversation. */
test("recovery removes only confirmed terminal turns and preserves unknown and active submissions", async () => {
  const db = storage();
  const records = ["finished", "active", "missing"].map(id => ({
    version: 2, mode: "quick", id, owner: "alice", sessionId: "same-session",
    sessionKey: id, turnKey: id, input: id, fileIds: [], responseKey: "response-" + id,
    response: {provider: "opencode", model: "fixed", timeout_seconds: null,
      reasoning_display_policy: "hidden"},
  } as PendingSubmission));
  records.forEach(record => savePendingSubmission(db, record));
  const remaining = await reconcilePendingSubmissions(db, "alice", records, async record =>
    record.turnKey === "finished" ? "completed" : record.turnKey === "active" ? "running" : null);
  assert.deepEqual(remaining.map(record => record.id), ["active", "missing"]);
  assert.deepEqual(readPendingSubmissions(db, "alice").map(record => record.id), ["active", "missing"]);
  await assert.rejects(reconcilePendingSubmissions(db, "alice", remaining, async () => {
    throw new Error("read unavailable");
  }), /read unavailable/);
  assert.equal(readPendingSubmissions(db, "alice").length, 2);
});

/** Quick recovery reuses saved model parameters and derives only server-returned message identity. */
test("quick submission preserves response identity and model across reload", () => {
  const db = storage();
  const request: PendingSubmission = {
    version: 2, mode: "quick", id: "quick-id", owner: "alice", sessionId: null,
    sessionKey: "session-key", turnKey: "turn-key", input: "hello", fileIds: [],
    responseKey: "response-key",
    memoryDisclosures: [{entry_id: "11111111-1111-4111-8111-111111111111", version: 2,
      scope: "personal", grant_id: "22222222-2222-4222-8222-222222222222", grant_version: 3}],
    response: {provider: "opencode", model: "saved-model", timeout_seconds: null,
      reasoning_display_policy: "provider-visible", reasoning: {enabled: true, effort: "medium"}},
  };
  savePendingSubmission(db, request);
  const restored = readPendingSubmissions(db, "alice")[0];
  assert.deepEqual(restored, request);
  const payload = quickResponseRequest(restored, "server-run", "server-message");
  assert.equal(payload.idempotency_key, "response-key");
  assert.equal(payload.model, "saved-model");
  assert.equal(payload.run_id, "server-run");
  assert.equal(payload.current_user_message_id, "server-message");
  assert.equal(payload.stream, true);
  assert.deepEqual(readPendingSubmissions(db, "bob"), []);
});

/** Do not convert a saved alias to the catalog preview when recovering a submitted turn. */
test("quick and agent keep a providerless default across request construction and reload", () => {
  const db = storage();
  const request: PendingSubmission = {
    version: 2, mode: "quick", id: "quick-default", owner: "alice", sessionId: null,
    sessionKey: "session-key", turnKey: "turn-key", input: "hello", fileIds: [],
    responseKey: "response-key",
    response: {model: "default", timeout_seconds: null, reasoning_display_policy: "hidden"},
  };
  savePendingSubmission(db, request);
  const payload = quickResponseRequest(readPendingSubmissions(db, "alice")[0], "run", "message");
  assert.equal(payload.model, "default");
  assert.equal("provider" in payload, false);
  const agent = createGeneralAgentWorkflowRequest({binding: {model: "default"},
    reviewPolicy: "always", maxParallelAgents: 1, idempotencyKey: "agent-default"});
  for (const role of Object.values(agent.role_bindings)) assert.deepEqual(role, {model:"default"});
});

/** Corrupt quick parameters must stop recovery rather than silently use current UI defaults. */
test("quick recovery rejects missing model or response key", () => {
  for (const response of [{provider: "opencode"}, {provider: "opencode", model: "saved-model"}]) {
    const db = storage();
    db.setItem("nexuspilot:pending-submissions:alice", JSON.stringify([{
      version: 2, mode: "quick", id: "quick-id", owner: "alice", sessionId: null,
      sessionKey: "session", turnKey: "turn", input: "hello", fileIds: [], response,
    }]));
    assert.throws(() => readPendingSubmissions(db, "alice"), /无法读取/);
  }
});

/** Use a persistent in-memory store across simulated page instances. */
function storage() {
  const values = new Map<string, string>();
  return { get length() { return values.size; }, key: (index: number) => [...values.keys()][index] ?? null,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
    removeItem: (key: string) => { values.delete(key); } };
}

/** Model/session/turn identities survive reload and are isolated by authenticated owner. */
test("stable submission survives new-session response loss and remains until terminal", () => {
  const db = storage();
  const request = { version: 1, id: "id", owner: "alice", sessionId: null,
    sessionKey: "session-key", turnKey: "turn-key", input: "hello", fileIds: [],
    workflow: createGeneralAgentWorkflowRequest({binding: {provider:"opencode", model:"test"},
      reviewPolicy: "never", maxParallelAgents: 1, idempotencyKey: "workflow-key"}) } as PendingSubmission;
  savePendingSubmission(db, request);
  assert.deepEqual(readPendingSubmissions(db, "alice"), JSON.parse(JSON.stringify([request])));
  const disclosed = {...request, memoryDisclosures: [{entry_id: "12345678-1234-1234-1234-123456789abc",
    version: 2, scope: "personal" as const}]};
  savePendingSubmission(db, disclosed);
  assert.deepEqual(readPendingSubmissions(db, "alice")[0].memoryDisclosures, disclosed.memoryDisclosures);
  assert.equal(JSON.stringify(disclosed.memoryDisclosures).includes("text"), false);
  savePendingSubmission(db, request);
  assert.deepEqual(readPendingSubmissions(db, "bob"), []);
  savePendingSubmission(db, { ...request, sessionId: "returned-session" });
  assert.equal(readPendingSubmissions(db, "alice").length, 1);
  assert.equal(readPendingSubmissions(db, "alice")[0].turnKey, "turn-key");
  finishPendingSubmission(db, "alice", "other-id");
  assert.equal(readPendingSubmissions(db, "alice").length, 1);
  finishPendingSubmission(db, "alice", "id");
  assert.deepEqual(readPendingSubmissions(db, "alice"), []);
});

/** A denied browser write must be visible before any HTTP side effect. */
test("storage denial is not swallowed", () => {
  const db = storage();
  db.setItem = () => { throw new Error("quota"); };
  assert.throws(() => savePendingSubmission(db,
    { version: 1, id: "id", owner: "alice" } as PendingSubmission), /quota/);
});

/** Interleaved writes from different tabs must not replace an unrelated pending request. */
test("concurrent session records do not overwrite each other", () => {
  const db = storage();
  const request = {version:1,id:"first",owner:"alice",sessionId:null,sessionKey:"session-key",
    turnKey:"turn-key",input:"hello",fileIds:[],workflow:createGeneralAgentWorkflowRequest({
      binding:{provider:"opencode",model:"test"},reviewPolicy:"never",maxParallelAgents:1,
      idempotencyKey:"workflow-key",
    })} as PendingSubmission;
  const write = db.setItem;
  let interleave = true;
  db.setItem = (key, value) => {
    if (interleave) {
      interleave = false;
      savePendingSubmission(db, {...request,id:"second",sessionKey:"second-session"});
    }
    write(key, value);
  };
  savePendingSubmission(db, request);
  assert.deepEqual(readPendingSubmissions(db,"alice").map(item => item.id).sort(), ["first","second"]);
  finishPendingSubmission(db,"alice","first");
  assert.equal(readPendingSubmissions(db,"alice")[0].id,"second");
});
