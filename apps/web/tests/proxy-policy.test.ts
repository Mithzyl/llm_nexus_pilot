import assert from "node:assert/strict";
import test from "node:test";

import { isAllowedProxyRoute } from "../lib/proxy-policy";

/** Browser sessions may read approved App metadata but never proxy operator credentials. */
test("only delegated application key metadata can pass through the browser", () => {
  assert.equal(isAllowedProxyRoute("GET", ["me", "application-keys"]), true);
  for (const method of ["POST", "DELETE", "PUT", "PATCH"]) {
    assert.equal(isAllowedProxyRoute(method, ["me", "application-keys"]), false);
  }
  for (const action of ["keys", "usage", "access"]) {
    assert.equal(isAllowedProxyRoute("GET", ["internal", "applications", "demo", action]), false);
  }
});

/** The browser may read its own change receipts, never collect external proposals or post results. */
test("memory receipts are native and read-only", () => {
  assert.equal(isAllowedProxyRoute("GET", ["runs", "r", "memory-changes"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["runs", "r", "memory-changes"]), false);
  assert.equal(isAllowedProxyRoute("GET", ["app", "runs", "r", "memory-proposals"]), false);
  assert.equal(isAllowedProxyRoute("GET", ["runs", "r", "memory-proposals"]), false);
});

/** Password recovery exposes availability and explicit submissions, not arbitrary auth actions. */
test("password reset exposes only its documented methods", () => {
  assert.equal(isAllowedProxyRoute("GET", ["auth", "password-reset"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["auth", "password-reset"]), false);
  for (const action of ["request", "verify"]) {
    assert.equal(isAllowedProxyRoute("POST", ["auth", "password-reset", action]), true);
    assert.equal(isAllowedProxyRoute("GET", ["auth", "password-reset", action]), false);
  }
});

/** MCP management uses exact browser routes, never a generic remote URL proxy. */
test("MCP management exposes only configured connection actions", () => {
  assert.equal(isAllowedProxyRoute("GET", ["me", "mcp-connections"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["me", "mcp-connections"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["me", "mcp-connections", "discover"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["me", "mcp-connections", "execute"]), false);
});

/** Browser consent endpoints are available, but confidential App operations stay server-only. */
test("account linking exposes browser consent without App credentials", () => {
  assert.equal(isAllowedProxyRoute("GET", ["me", "account-links"]), true);
  for (const operation of ["preview", "confirm", "revoke"]) {
    assert.equal(isAllowedProxyRoute("POST", ["me", "account-links", operation]), true);
    assert.equal(isAllowedProxyRoute("GET", ["me", "account-links", operation]), false);
  }
  assert.equal(isAllowedProxyRoute("POST", ["app", "me", "account-link-requests"]), false);
  assert.equal(isAllowedProxyRoute("POST", ["auth", "app", "exchange"]), false);
});

/** Saved execution files allow reads and downloads, never browser writes or deletion. */
test("execution artifacts expose read-only routes", () => {
  for (const path of [["artifacts"], ["artifacts", "id"], ["artifacts", "id", "content"]]) {
    assert.equal(isAllowedProxyRoute("GET", path), true);
    assert.equal(isAllowedProxyRoute("POST", path), false);
    assert.equal(isAllowedProxyRoute("DELETE", path), false);
  }
});

test("allows only the UI resource and method combinations", () => {
  assert.equal(isAllowedProxyRoute("GET", ["providers"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["models"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["prompt-templates"]), false);
  assert.equal(
    isAllowedProxyRoute("GET", ["context-builds", "context-1", "evidence"]),
    true,
  );
  assert.equal(isAllowedProxyRoute("POST", ["responses"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["attempts", "attempt-1", "events"]), true);
  assert.equal(
    isAllowedProxyRoute("GET", ["attempts", "attempt-1", "reasoning-blocks"]),
    true,
  );
  assert.equal(isAllowedProxyRoute("POST", ["attempts", "attempt-1", "events"]), false);
  assert.equal(isAllowedProxyRoute("GET", ["sessions", "session-1", "messages"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["sessions", "session-1", "messages", "latest"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["sessions", "session-1", "turns"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["sessions", "session-1", "latest-run"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["runs", "run-1", "agent-workflows"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["runs", "run-1", "agent-workflow"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["agent-workflows", "workflow-1"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["agent-workflows", "workflow-1", "result"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["agent-workflows", "workflow-1", "nodes"]), true);
  assert.equal(
    isAllowedProxyRoute("GET", ["agent-workflows", "workflow-1", "nodes", "node-1"]),
    true,
  );
  assert.equal(isAllowedProxyRoute("GET", ["agent-workflows", "workflow-1", "events"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["agent-workflows", "workflow-1", "cancel"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["agent-workflows", "workflow-1", "cancel"]), false);
  assert.equal(isAllowedProxyRoute("PATCH", ["sessions", "session-1"]), true);
  assert.equal(isAllowedProxyRoute("PATCH", ["sessions", "session-1", "messages"]), false);
  assert.equal(isAllowedProxyRoute("GET", ["memory", "facts"]), false);
  assert.equal(isAllowedProxyRoute("GET", ["me", "api-keys"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["me", "api-keys"]), true);
  assert.equal(isAllowedProxyRoute("DELETE", ["me", "api-keys", "key-1"]), true);
  assert.equal(isAllowedProxyRoute("PATCH", ["me", "api-keys", "key-1"]), false);
  assert.equal(isAllowedProxyRoute("GET", ["memories"]), false);
  assert.equal(isAllowedProxyRoute("POST", ["memories"]), false);
  assert.equal(isAllowedProxyRoute("PATCH", ["memories", "memory-1"]), false);
  assert.equal(isAllowedProxyRoute("DELETE", ["memories", "memory-1"]), false);
  assert.equal(isAllowedProxyRoute("GET", ["memories", "memory-1"]), false);
  assert.equal(isAllowedProxyRoute("POST", ["projects"]), true);
});

/** Project product routes never expose internal Memory policy or arbitrary workspace binding. */
test("projects expose explicit copies and conversations but not memory administration", () => {
  assert.equal(isAllowedProxyRoute("POST", ["projects", "p", "files"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["projects", "p", "files", "f", "content"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["projects", "p", "files", "f", "materialize"]), true);
  assert.equal(isAllowedProxyRoute("POST", ["projects", "p", "files", "f", "attachments"]), true);
  assert.equal(isAllowedProxyRoute("GET", ["projects", "p", "files", "f", "attachments"]), false);
  assert.equal(isAllowedProxyRoute("POST", ["projects", "p", "sessions"]), true);
  assert.equal(isAllowedProxyRoute("PATCH", ["projects", "p", "memory-policy"]), false);
  assert.equal(isAllowedProxyRoute("POST", ["projects", "p", "workspaces"]), false);
  assert.equal(isAllowedProxyRoute("DELETE", ["projects", "p", "files", "f"]), false);
});
