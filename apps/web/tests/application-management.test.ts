import test from "node:test";
import assert from "node:assert/strict";
import { applicationRoleLabel, applicationExpiry, overlappingKey, issueAppKey, rotateAppKey, revokeAppKey,
  listAppMembers, grantAppMember, removeAppMember } from "../lib/application-management";
import type { ApplicationKey } from "../lib/types";

/** Empty expiry is allowed, but an invalid or past date must not create an unlimited key. */
test("application expiry distinguishes invalid input and a deliberate no-expiry choice", () => {
  const now = Date.UTC(2026, 0, 1);
  assert.equal(applicationExpiry("", now), null);
  assert.equal(applicationExpiry("bad", now), undefined);
  assert.equal(applicationExpiry("2026-01-01T00:00:00Z", now), undefined);
  assert.equal(applicationExpiry("2026-02-01T08:10:00+08:00", now), "2026-02-01T00:10:00.000Z");
});

/** A retired replacement must not leave its predecessor marked as awaiting a switch. */
test("rotation guidance is based on live relations, not names", () => {
  const old = {key_id:"a", name:"后台", rotated_from_key_id:null, revoked_at:null, expires_at:null} as ApplicationKey;
  const next = {...old,key_id:"b",rotated_from_key_id:old.key_id};
  assert.equal(overlappingKey(old,[old,next]), "old");
  assert.equal(overlappingKey(next,[old,next]), "new");
  assert.equal(overlappingKey(old,[old,{...next,revoked_at:"2026-01-01"}]), null);
  assert.equal(overlappingKey(next,[{...old,expires_at:"2020-01-01"},next]), null);
  assert.equal(overlappingKey(old,[old,{...old,key_id:"c"}]),null);
  assert.equal(applicationRoleLabel("viewer"),"查看者");
});

/** Browser writes identify the App, target and submission, never an acting operator. */
test("member changes and key mutations carry stable IDs on browser-only routes", async () => {
  const original = globalThis.fetch;
  const calls: unknown[] = [];
  globalThis.fetch = (async (url, init) => {
    assert.equal(init?.cache, "no-store");
    assert.equal(init?.credentials, "same-origin");
    calls.push([String(url),init?.method ?? "GET",init?.body ? JSON.parse(String(init.body)) : null]);
    return Response.json({});
  }) as typeof fetch;
  try {
    const payload = {name:"开发",environment:"development" as const,interfaces:["standard" as const],
      scopes:["read" as const],expires_at:null,request_id:"request"};
    const member = {user_id:"operator",role:"viewer" as const,expected_version:3};
    await listAppMembers("retail");
    await grantAppMember("retail",member);
    await removeAppMember("retail",{user_id:member.user_id,expected_version:4});
    await issueAppKey("retail",payload);
    await rotateAppKey("retail","abcd","replace");
    await revokeAppKey("retail","abcd");
    const base = "/api/nexus/me/applications/retail/";
    assert.deepEqual(calls, [
      [base+"members","GET",null],
      [base+"members","PUT",member],
      [base+"members/revoke","POST",{user_id:"operator",expected_version:4}],
      [base+"keys","POST",payload],
      [base+"keys/abcd/rotate","POST",{request_id:"replace"}],
      [base+"keys/abcd","DELETE",null],
    ]);
  } finally { globalThis.fetch = original; }
});
