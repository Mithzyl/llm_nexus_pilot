import assert from "node:assert/strict";
import test from "node:test";
import { appendQuickProgress, readQuickProgress, type QuickProgressPage } from "../lib/quick-progress";

const page: QuickProgressPage = {
  run_id: "run", response_execution_id: "execution", status: "running", tool_call_count: 1,
  through_sequence: 2, has_more: true, items: [
    {sequence: 1, attempt_id: "one", text_delta: "查询中"},
    {sequence: 2, attempt_id: "one", text_delta: null, tool_boundary: true},
  ],
};
const next = {...page, has_more: false, through_sequence: 4, items: [
  {sequence: 3, attempt_id: "two", text_delta: "回答"},
  {sequence: 4, attempt_id: "two", text_delta: "正文"},
]};

/** Catch up from the server cursor, replacing earlier tool text and ignoring duplicate reads. */
test("quick reconnect follows the turn cursor across tool rounds", async () => {
  const cursors: number[] = [];
  assert.equal(appendQuickProgress("run", undefined, page).text, "");
  const draft = await readQuickProgress("run", undefined, async after => {
    cursors.push(after);
    return after ? next : page;
  });
  assert.deepEqual(cursors, [0, 2]);
  assert.equal(draft.text, "回答正文");
  assert.equal(appendQuickProgress("run", draft, next).text, draft.text);
  assert.throws(() => appendQuickProgress("wrong", draft, next));
  assert.throws(() => appendQuickProgress("run", draft, {...next, response_execution_id: "other"}));
  assert.throws(() => appendQuickProgress("run", undefined, next));
  assert.equal(appendQuickProgress("run", draft, {...next, status: "cancelled"}).text, "");
});
