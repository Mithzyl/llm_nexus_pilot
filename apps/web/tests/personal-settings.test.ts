import assert from "node:assert/strict";
import test from "node:test";
import { personalAccountInitial, memoryErrorMessage } from "../lib/personal-settings";
import { filterMemories, memoryDestination, memoryScopeName, receiptLabel } from "../lib/memory-view";
import { displayKeyState, withoutPlaintext } from "../lib/key-display";

/** Sensitive confirmations must identify the exact target rather than imply a personal save. */
test("memory confirmations distinguish hosted applications from personal and project targets", () => {
  assert.equal(memoryScopeName("native"), "个人记忆");
  assert.equal(memoryScopeName("native", "p1"), "当前项目记忆");
  assert.equal(memoryScopeName("personal_assistant"), "Personal Assistant 托管记忆");
  assert.equal(memoryScopeName("retail"), "Retail 托管记忆");
});

/** Ambiguous or malformed locations must not silently open a different writable memory scope. */
test("memory addresses pick one project, personal account or hosted entry", () => {
  assert.deepEqual(memoryDestination({}), {entry: "native"});
  assert.deepEqual(memoryDestination({project:"p1"}), {entry:"native", projectId:"p1"});
  assert.deepEqual(memoryDestination({entry:"retail"}), {entry:"retail"});
  for (const query of [{project:"../me"}, {entry:"unknown"}, {project:["a", "b"]},
    {project:"p1", entry:"retail"}, {project:""}]) {
    assert.equal(memoryDestination(query), null);
  }
});

/** Key collections retain only metadata. Revocation takes precedence over expiry. */
test("separates a one-time key from its masked record and resolves display state", () => {
  const created = {api_key_id:"k1", masked_key:"np_…1234", key:"fixture-once", name:"研究",
    created_at:"2026-01-01T00:00:00Z", revoked_at:null, scopes: ["read" as const],
    last_used_at:null, expires_at:"2026-02-01T00:00:00Z"};
  const record = withoutPlaintext(created);
  assert.ok(!("key" in record));
  assert.equal(record.masked_key, created.masked_key);
  assert.equal(displayKeyState(record, Date.UTC(2026,0,2)), "可用");
  assert.equal(displayKeyState(record, Date.UTC(2026,0,2), true), "应用停用");
  assert.equal(displayKeyState(record, Date.UTC(2026,1,1)), "已过期");
  assert.equal(displayKeyState({...record, revoked_at:"2026-01-05T00:00:00Z"}), "已撤销");
});

/** Search includes provenance, applies status and type together, and never presents drafts as saved. */
test("memory filters and receipt labels distinguish suggestions from facts", () => {
  const candidate = {entry_id:"demo", text:"偏好先给结论", status:"candidate" as const, version:1,
    sensitive:false, source:{text_origin:"model_summary", sources:[{quote:"TL;DR"}]}};
  const entries = [candidate, {...candidate, entry_id:"second", status:"active" as const}];
  assert.deepEqual(filterMemories(entries, "tl;dr", "candidate", "free_text"), [candidate]);
  assert.deepEqual(filterMemories(entries, "结论", "active", "place"), []);
  assert.match(receiptLabel("generated"), /未保存/);
  assert.match(receiptLabel("candidate"), /待确认/);
  assert.match(receiptLabel("superseded"), /变化/);
  assert.match(receiptLabel("superseded", "active"), /已保存/);
});

/** Account initials remain independent of the memory API migration. */
test("account initial supports empty and multilingual names", () => {
  assert.equal(personalAccountInitial(" 张三 "), "张");
  assert.equal(personalAccountInitial(""), "N");
});

/** Product errors stay distinct and never display raw object or credential diagnostics. */
test("memory errors explain closure, confirmation and conflict", () => {
  assert.match(memoryErrorMessage(new Error("memory_disabled")), /关闭/);
  assert.match(memoryErrorMessage(new Error("memory_confirmation_required")), /确认/);
  assert.match(memoryErrorMessage(new Error("memory_version_conflict")), /刷新/);
  assert.equal(memoryErrorMessage(new Error("private raw failure")), "记忆操作未完成，请刷新确认状态后重试。");
});
