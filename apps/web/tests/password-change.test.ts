import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { changeCurrentPassword, NexusApiError } from "../lib/api";
import { passwordChangeError, validatePasswordChange } from "../lib/personal-settings";

/** Only a browser account has a password; the form must not be rendered until opened. */
test("settings offer password changes only to a signed-in account", async () => {
  const { AccountSecurity } = await import("../components/settings/AccountSecurity");
  for (const signedIn of [true, false]) {
    const html = renderToStaticMarkup(createElement(AccountSecurity, { isBrowserSession: signedIn }));
    assert.equal(html.includes("修改密码"), signedIn);
    assert.doesNotMatch(html, /type="password"/);
  }
});

/** Count Unicode code points as the API does and observe its password verifier's UTF-8 limit. */
test("rejects missing, invalid or mismatched passwords before submission", () => {
  const next = "文".repeat(12);
  assert.equal(validatePasswordChange("", next, next)?.field, "current_password");
  assert.equal(validatePasswordChange("old", "😀".repeat(6), next)?.field, "new_password");
  assert.equal(validatePasswordChange("old", "文".repeat(342), next)?.field, "new_password");
  assert.equal(validatePasswordChange(next, next, next)?.field, "new_password");
  assert.equal(validatePasswordChange("old", next, next + " ")?.field, "confirmation");
  assert.equal(validatePasswordChange("old", next, next), null);
});

/** Send precisely two values, without stripping spaces or persisting a credential in the URL. */
test("password change uses the same-origin browser session and accepts an empty 204", async () => {
  const original = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async (url, init) => {
    calls++;
    assert.equal(url, "/api/nexus/auth/password/change");
    assert.equal(init?.method, "POST");
    assert.equal(init?.credentials, "same-origin");
    assert.equal(init?.cache, "no-store");
    assert.deepEqual(JSON.parse(String(init?.body)), {
      current_password: " old fixture ", new_password: " new fixture password ",
    });
    return new Response(null, { status: 204 });
  };
  try {
    await changeCurrentPassword(" old fixture ", " new fixture password ");
    assert.equal(calls, 1);
  } finally {
    globalThis.fetch = original;
  }
});

/** An expired login and a mistyped current password both return 401; never echo other details. */
test("password errors distinguish wrong credentials, session expiry and unknown outcomes", () => {
  assert.match(passwordChangeError(new NexusApiError("当前密码不正确。", 401)), /当前密码不正确/);
  assert.match(passwordChangeError(new NexusApiError("登录会话无效或已过期。", 401)), /重新登录/);
  assert.match(passwordChangeError(new NexusApiError("private detail", 403)), /刷新/);
  assert.doesNotMatch(passwordChangeError(new Error("private detail")), /private detail/);
});
