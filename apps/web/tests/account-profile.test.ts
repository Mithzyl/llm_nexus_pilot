import assert from "node:assert/strict";
import test from "node:test";
import { changeLoginEmail, changeNickname, getAccountProfile } from "../lib/api";
import { validateLoginEmail, validateNewPassword } from "../lib/personal-settings";

/** Send no target user, code or password in URLs; rename and email changes are separate. */
test("the browser account API only edits the session owner", async () => {
  const original = globalThis.fetch;
  const calls: unknown[] = [];
  globalThis.fetch = async (url, init) => {
    assert.equal(init?.credentials, "same-origin");
    assert.equal(init?.cache, "no-store");
    calls.push([url, init?.method ?? "GET", init?.body ? JSON.parse(String(init.body)) : null]);
    return Response.json({ display_name: "昵称", email: "profile@example.test" });
  };
  try {
    await getAccountProfile();
    await changeNickname("我的账户");
    await changeLoginEmail("new@example.test", "new@example.test", " test password ");
    assert.deepEqual(calls, [
      ["/api/nexus/auth/profile", "GET", null],
      ["/api/nexus/auth/profile", "PATCH", { display_name: "我的账户" }],
      ["/api/nexus/auth/email/change", "POST", {
        new_email: "new@example.test", confirm_email: "new@example.test",
        current_password: " test password ",
      }],
    ]);
  } finally {
    globalThis.fetch = original;
  }
});

/** Confirm the intended mailbox without issuing email codes and reuse the password byte limit. */
test("email changes and recovery catch mistakes before submission", () => {
  const current = "old@example.test";
  const next = "new@example.test";
  assert.match(validateLoginEmail(current, current.toUpperCase(), current) ?? "", /当前/);
  assert.match(validateLoginEmail(current, next, current) ?? "", /不一致/);
  assert.equal(validateLoginEmail(current, next, next.toUpperCase()), null);
  assert.equal(validateNewPassword("密".repeat(342), "密".repeat(342))?.field, "new_password");
  assert.equal(validateNewPassword("passphrase-2026", "passphrase-2027")?.field, "confirmation");
  assert.equal(validateNewPassword("passphrase-2026", "passphrase-2026"), null);
});
