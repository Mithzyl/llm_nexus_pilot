import assert from "node:assert/strict";
import test from "node:test";
import { NextRequest } from "next/server";

process.env.NEXUSPILOT_API_KEY = "route-test-key";
process.env.NEXUSPILOT_API_URL = "https://nexus.test";

let GET: typeof import("../app/api/nexus/[...path]/route").GET;
let POST: typeof import("../app/api/nexus/[...path]/route").POST;
let PATCH: typeof import("../app/api/nexus/[...path]/route").PATCH;
let DELETE: typeof import("../app/api/nexus/[...path]/route").DELETE;
let PUT: typeof import("../app/api/nexus/[...path]/route").PUT;
const originalFetch = globalThis.fetch;

/** Both email proof flows begin before sign-in; neither can bypass exact Origin validation. */
test("registration and password reset require same origin without a login cookie", async () => {
  const calls: string[] = [];
  globalThis.fetch = (async (url) => {calls.push(String(url)); return Response.json({message: "accepted"});}) as typeof fetch;
  try {
    for (const path of [
      "auth/registration/request", "auth/registration/verify",
      "auth/password-reset/request", "auth/password-reset/verify",
    ]) {
      const accepted = await POST(new NextRequest(`http://localhost/api/nexus/${path}`, {method: "POST", headers: {"content-type": "application/json", origin: "http://localhost"},
        body: JSON.stringify({email: "fixture@example.test"})}), createContext(path));
      assert.equal(accepted.status, 200);
      const denied = await POST(new NextRequest(`http://localhost/api/nexus/${path}`, {method: "POST", headers: {origin: "https://foreign.example"}}), createContext(path));
      assert.equal(denied.status, 403);
    }
    assert.equal(calls.length, 4);
  } finally {globalThis.fetch = originalFetch;}
});

/** Nickname and email updates are not public email proof endpoints. */
test("account profile edits still require browser CSRF and same origin", async () => {
  const forwarded: string[] = [];
  globalThis.fetch = async (url, init) => {
    const headers = new Headers(init?.headers);
    assert.match(headers.get("cookie") ?? "", /nexuspilot_session=fixture/);
    forwarded.push(`${init?.method} ${new URL(String(url)).pathname}`);
    return Response.json({ display_name: "Alex", email: "alex@example.test" });
  };
  try {
    for (const [method, path, handler] of [
      ["PATCH", "auth/profile", PATCH],
      ["POST", "auth/email/change", POST],
    ] as const) {
      for (const [origin, token, expected] of [
        ["https://other.test", "test-csrf", 403],
        ["http://localhost", "", 403],
        ["http://localhost", "test-csrf", 200],
      ] as const) {
        const request = new NextRequest(`http://localhost/api/nexus/${path}`, {
          method,
          headers: { origin, "content-type": "application/json", "x-csrf-token": token,
            cookie: "nexuspilot_session=fixture; nexuspilot_csrf=test-csrf" },
          body: JSON.stringify({}),
        });
        assert.equal((await handler(request, createContext(path))).status, expected);
      }
    }
    assert.deepEqual(forwarded, ["PATCH /api/v1/auth/profile", "POST /api/v1/auth/email/change"]);
  } finally { globalThis.fetch = originalFetch; }
});

/** Disclosure grants must check the saved Run owner before forwarding any mutation. */
test("memory disclosure is forwarded only for an owned Run", async () => {
  for (const owner of ["nexuspilot-web", "other-user"]) {
    let mutations = 0;
    globalThis.fetch = (async (_url, init) => {
      if (init?.method === "POST") {
        mutations++;
        assert.equal(JSON.parse(String(init.body)).action, "disclose");
        return Response.json({status: "active"});
      }
      return Response.json({run_id: "prepared", user_id: owner});
    }) as typeof fetch;
    try {
      const response = await POST(createRequest("runs/prepared/user-memories", {
        method: "POST", headers: {"content-type": "application/json"},
        body: JSON.stringify({action: "disclose", entry_id: "entry", expected_version: 1,
          scope: "personal", confirmed_sensitive: true, key: "grant"}),
      }), createContext("runs/prepared/user-memories"));
      assert.equal(response.status, owner === "nexuspilot-web" ? 200 : 404);
      assert.equal(mutations, owner === "nexuspilot-web" ? 1 : 0);
    } finally { globalThis.fetch = originalFetch; }
  }
});

/** Forward download headers and bytes while retaining backend owner-denial responses. */
test("artifact downloads retain attachment headers and authorization failures", async () => {
  for (const status of [200, 404, 503]) {
    globalThis.fetch = (async () => new Response(status === 200 ? "total\n69\n" : "unavailable", {
      status, headers: { "content-type": "application/octet-stream",
        "content-disposition": "attachment; filename=result.csv" },
    })) as typeof fetch;
    try {
      const response = await GET(createRequest("artifacts/test/content"),
        createContext("artifacts/test/content"));
      assert.equal(response.status, status);
      assert.equal(response.headers.get("cache-control"), "no-store");
      if (status === 200) {
        assert.match(response.headers.get("content-disposition") ?? "", /result.csv/);
        assert.equal(await response.text(), "total\n69\n");
      }
    } finally { globalThis.fetch = originalFetch; }
  }
});
/** Prepared Run cancellation must check ownership before forwarding the bodyless mutation. */
test("prepared Run cancellation is forwarded only for the current user", async () => {
  for (const owner of ["nexuspilot-web", "other-user"]) {
    let mutations = 0;
    globalThis.fetch = (async (_url, init) => {
      if (init?.method === "POST") {
        mutations += 1;
        return Response.json({ run_id: "prepared", status: "cancelled", user_id: owner });
      }
      return Response.json({ run_id: "prepared", status: "pending", user_id: owner });
    }) as typeof fetch;
    try {
      const response = await POST(createRequest("runs/prepared/cancel", { method: "POST" }),
        createContext("runs/prepared/cancel"));
      // Resource ownership failures hide existence using the established 404 policy.
      assert.equal(response.status, owner === "nexuspilot-web" ? 200 : 404);
      assert.equal(mutations, owner === "nexuspilot-web" ? 1 : 0);
    } finally { globalThis.fetch = originalFetch; }
  }
});

/** Removing the model deadline must preserve browser abort and response-body cancellation. */
test("unbounded responses forward null timeout and propagate cancellation upstream", async () => {
  const controller = new AbortController();
  let upstreamSignal: AbortSignal | null | undefined;
  let bodyCancelled = false;
  globalThis.fetch = (async (url, init) => {
    if (String(url).endsWith("/runs/run-1")) {
      return Response.json({ run_id: "run-1", user_id: "nexuspilot-web" });
    }
    upstreamSignal = init?.signal;
    assert.equal(JSON.parse(String(init?.body)).timeout_seconds, null);
    return new Response(new ReadableStream({
      cancel() { bodyCancelled = true; },
    }), { headers: { "content-type": "text/event-stream" } });
  }) as typeof fetch;
  try {
    const response = await POST(createRequest("responses", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ run_id: "run-1", timeout_seconds: null, stream: true }),
      signal: controller.signal,
    }), createContext("responses"));
    assert.equal(response.status, 200);
    controller.abort();
    assert.equal(upstreamSignal?.aborted, true);
    await response.body?.cancel();
    assert.equal(bodyCancelled, true);
  } finally { globalThis.fetch = originalFetch; }
});

test.before(async () => {
  const route = await import("../app/api/nexus/[...path]/route");
  GET = route.GET;
  POST = route.POST;
  PATCH = route.PATCH;
  DELETE = route.DELETE;
  PUT = route.PUT;
});

/** Build a same-origin request for one proxy path. */
function createRequest(
  path: string,
  init?: ConstructorParameters<typeof NextRequest>[1],
): InstanceType<typeof NextRequest> {
  const configuredFetch = globalThis.fetch as typeof fetch & { authenticationWrapped?: boolean };
  if (!configuredFetch.authenticationWrapped) {
    const authenticatedFetch = (async (input: RequestInfo | URL, fetchInit?: RequestInit) => {
      if (String(input).endsWith("/api/v1/auth/me")) {
        return Response.json({ user_id: "nexuspilot-web", authentication_method: "browser_session" });
      }
      return configuredFetch(input, fetchInit);
    }) as typeof fetch & { authenticationWrapped?: boolean };
    authenticatedFetch.authenticationWrapped = true;
    globalThis.fetch = authenticatedFetch;
  }
  const headers = new Headers(init?.headers);
  if (init?.method && init.method !== "GET") {
    headers.set("origin", "http://localhost");
    if (!headers.has("cookie")) headers.set("cookie", "nexuspilot_csrf=test-csrf");
    headers.set("x-csrf-token", headers.get("cookie")?.includes("csrf-value") ? "csrf-value" : "test-csrf");
  }
  return new NextRequest(`http://localhost/api/nexus/${path}`, { ...init, headers });
}

/** Build the catch-all route context expected by the Next.js handler. */
function createContext(path: string) {
  return { params: Promise.resolve({ path: path.split("/") }) };
}

test("forwards bounded raw file bytes without JSON coercion and rejects excessive bytes", async () => {
  const requests: RequestInit[] = [];
  globalThis.fetch = (async (_url, init) => {
    requests.push(init ?? {});
    return Response.json({ status: "ready" });
  }) as typeof fetch;
  try {
    const accepted = await PUT(createRequest("files/test/content", {
      method: "PUT", headers: { "content-type": "application/octet-stream" }, body: "hello",
    }), createContext("files/test/content"));
    assert.equal(accepted.status, 200);
    assert.equal(new TextDecoder().decode(requests[0].body as Uint8Array), "hello");
    const large = await PUT(createRequest("files/test/content", {
      method: "PUT", body: new Uint8Array(2 * 1024 * 1024),
    }), createContext("files/test/content"));
    assert.equal(large.status, 200);
    assert.equal((requests[1].body as Uint8Array).byteLength, 2 * 1024 * 1024);
    const denied = await PUT(createRequest("files/test/content", {
      method: "PUT", body: new Uint8Array(20 * 1024 * 1024 + 1),
    }), createContext("files/test/content"));
    assert.equal(denied.status, 413);
    assert.equal(requests.length, 2);
  } finally { globalThis.fetch = originalFetch; }
});

/** A password change is authenticated, unlike registration; do not forward bad origin or CSRF. */
test("password changes require a matching browser CSRF token and the same origin", async () => {
  const path = "auth/password/change";
  let forwarded = 0;
  globalThis.fetch = async (url, init) => {
    forwarded++;
    assert.equal(String(url), "https://nexus.test/api/v1/auth/password/change");
    const headers = new Headers(init?.headers);
    assert.equal(headers.get("x-csrf-token"), "test-csrf");
    assert.match(headers.get("cookie") ?? "", /nexuspilot_session=fixture/);
    return new Response(null, { status: 204 });
  };
  try {
    for (const [origin, token, expected] of [
      ["https://other.test", "test-csrf", 403],
      ["http://localhost", "wrong", 403],
      ["http://localhost", "test-csrf", 204],
    ] as const) {
      const request = new NextRequest(`http://localhost/api/nexus/${path}`, {
        method: "POST",
        headers: { origin, "content-type": "application/json", "x-csrf-token": token,
          cookie: "nexuspilot_session=fixture; nexuspilot_csrf=test-csrf" },
        body: JSON.stringify({ current_password: "old synthetic", new_password: "new synthetic" }),
      });
      assert.equal((await POST(request, createContext(path))).status, expected);
    }
    assert.equal(forwarded, 1);
  } finally { globalThis.fetch = originalFetch; }
});

test("forwards login cookies and does not require a pre-existing user session", async () => {
  const upstreamCalls: Array<{ url: string; cookie: string | null }> = [];
  globalThis.fetch = (async (input, init) => {
    const headers = new Headers(init?.headers);
    upstreamCalls.push({ url: String(input), cookie: headers.get("cookie") });
    return new Response(JSON.stringify({ user_id: "authenticated-user" }), {
      status: 200,
      headers: [
        ["content-type", "application/json"],
        ["set-cookie", "nexuspilot_session=opaque; Path=/; HttpOnly; SameSite=Lax"],
        ["set-cookie", "nexuspilot_csrf=csrf; Path=/; SameSite=Lax"],
      ],
    });
  }) as typeof fetch;

  try {
    const response = await POST(
      createRequest("auth/login", {
        method: "POST",
        headers: { "content-type": "application/json", origin: "http://localhost" },
        body: JSON.stringify({ email: "user@example.com", password: "strong-password" }),
      }),
      createContext("auth/login"),
    );

    assert.equal(response.status, 200);
    assert.deepEqual(upstreamCalls, [
      { url: "https://nexus.test/api/v1/auth/login", cookie: "nexuspilot_csrf=test-csrf" },
    ]);
    const setCookies = (response.headers as Headers & { getSetCookie?: () => string[] })
      .getSetCookie?.() ?? [response.headers.get("set-cookie") ?? ""];
    assert.equal(setCookies.some((value) => value.includes("nexuspilot_session=opaque")), true);
    assert.equal(setCookies.some((value) => value.includes("nexuspilot_csrf=csrf")), true);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

/** Do not proxy ambiguous operator or App identities into a logged-in user's mutation. */
test("application key writes need a browser session and matching CSRF, not operator headers", async () => {
  const path = "me/applications/finance/keys";
  let mutations = 0;
  globalThis.fetch = (async (_input, init) => {
    if (init?.method === "POST") mutations++;
    return Response.json({ok:true});
  }) as typeof fetch;
  try {
    for (const control of ["x-application-id","x-internal-api-key","x-external-user-id","authorization"]) {
      const req = createRequest(path, {method:"POST",headers:{"content-type":"application/json",[control]:"foreign"},body:"{}"});
      assert.equal((await POST(req,createContext(path))).status,403);
    }
    const missing = new NextRequest("http://localhost/api/nexus/"+path, {
      method:"POST", headers:{origin:"http://localhost","content-type":"application/json"},body:"{}",
    });
    assert.equal((await POST(missing,createContext(path))).status,403);
    assert.equal(mutations,0);
    const allowed = createRequest(path, {method:"POST",headers:{"content-type":"application/json"},body:"{}"});
    const response=await POST(allowed,createContext(path));
    assert.equal(response.status,200);
    assert.equal(response.headers.get("cache-control"),"no-store");
    assert.equal(mutations,1);
  } finally { globalThis.fetch = originalFetch; }
});

/** Do not silently discard a second identity on privileged read requests. */
test("operations reject mixed credentials before resolving a user", async () => {
  const path = "me/operations/overview";
  for (const name of ["x-internal-api-key","x-application-id","x-external-user-id","authorization"]) {
    const request = createRequest(path, {method:"GET", headers:{[name]:"foreign"}});
    assert.equal((await GET(request,createContext(path))).status,403);
  }
});

test("stops a business request when the browser session is unauthenticated", async () => {
  const upstreamUrls: string[] = [];
  globalThis.fetch = (async (input) => {
    upstreamUrls.push(String(input));
    return Response.json({ detail: "需要登录。" }, { status: 401 });
  }) as typeof fetch;

  try {
    const request = new NextRequest("http://localhost/api/nexus/sessions");
    const response = await GET(request, createContext("sessions"));

    assert.equal(response.status, 401);
    assert.deepEqual(upstreamUrls, ["https://nexus.test/api/v1/auth/me"]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects cross-origin before lookup and missing-CSRF before a business mutation", async () => {
  let calls = 0;
  globalThis.fetch = (async () => {
    calls += 1;
    return Response.json({ user_id: "nexuspilot-web", authentication_method: "browser_session" });
  }) as typeof fetch;
  try {
    for (const origin of ["https://foreign.example", "http://localhost"]) {
      const response = await POST(new NextRequest("http://localhost/api/nexus/sessions", {
        method: "POST",
        headers: { origin, cookie: "nexuspilot_csrf=secret", "content-type": "application/json" },
        body: JSON.stringify({ title: "Forbidden creation" }),
      }), createContext("sessions"));
      assert.equal(response.status, 403);
    }
    assert.equal(calls, 1);
  } finally { globalThis.fetch = originalFetch; }
});

test("local mode permits same-origin writes without cookies and overrides the owner", async () => {
  const writes: unknown[] = [];
  globalThis.fetch = (async (input, init) => {
    if (String(input).endsWith("/api/v1/auth/me")) {
      return Response.json({ user_id: "nexuspilot-web", authentication_method: "local_deployment" });
    }
    writes.push(JSON.parse(String(init?.body)));
    return Response.json({ session_id: "local-session" }, { status: 201 });
  }) as typeof fetch;
  try {
    const response = await POST(new NextRequest("http://localhost/api/nexus/sessions", {
      method: "POST",
      headers: { origin: "http://localhost", "content-type": "application/json" },
      body: JSON.stringify({ title: "Local", user_id: "another-user" }),
    }), createContext("sessions"));
    assert.equal(response.status, 201);
    assert.deepEqual(writes, [{ title: "Local", user_id: "nexuspilot-web" }]);
  } finally { globalThis.fetch = originalFetch; }
});

for (const origin of [
  "http://localhost:3000", "http://127.0.0.1:3000", "http://[::1]:3000",
  "https://localhost:8443", "https://127.0.0.1:8443", "https://[::1]:8443",
]) {
  /** A browser's original Host must survive NextURL's loopback hostname normalization. */
  test(`permits a same-origin write addressed to ${origin}`, async () => {
    const originalUrl = new URL(origin);
    const upstreamUrls: string[] = [];
    globalThis.fetch = (async (input) => {
      upstreamUrls.push(String(input));
      return String(input).endsWith("/api/v1/auth/me")
        ? Response.json({ user_id: "nexuspilot-web", authentication_method: "local_deployment" })
        : Response.json({ session_id: "local-session" }, { status: 201 });
    }) as typeof fetch;
    try {
      const request = new NextRequest(`${origin}/api/nexus/sessions`, {
        method: "POST",
        headers: { origin, host: originalUrl.host, "content-type": "application/json" },
        body: JSON.stringify({ title: "Same-origin creation" }),
      });
      assert.equal(request.nextUrl.origin, `${originalUrl.protocol}//localhost:${originalUrl.port}`);
      const response = await POST(request, createContext("sessions"));
      assert.equal(response.status, 201);
      assert.deepEqual(upstreamUrls, [
        "https://nexus.test/api/v1/auth/me",
        "https://nexus.test/api/v1/sessions",
      ]);
    } finally { globalThis.fetch = originalFetch; }
  });
}

/** Invalid Origins and forged forwarding headers must fail before any upstream lookup. */
test("rejects cross-origin authority, protocol, port and malformed Origin before lookup", async () => {
  const cases: Array<{ name: string; origin?: string; host?: string; headers?: Record<string, string> }> = [
    { name: "different loopback alias", host: "127.0.0.1:3000", origin: "http://localhost:3000" },
    { name: "different IPv6 alias", host: "[::1]:3000", origin: "http://localhost:3000" },
    { name: "different host", origin: "http://foreign.example:3000" },
    { name: "different port", origin: "http://localhost:3001" },
    { name: "different scheme", origin: "https://localhost:3000" },
    { name: "missing Origin" },
    { name: "opaque Origin", origin: "null" },
    { name: "invalid Origin", origin: "not-an-origin" },
    { name: "Origin path", origin: "http://localhost:3000/path" },
    { name: "Origin credentials", origin: "http://user:secret@localhost:3000" },
    { name: "multiple Origins", origin: "http://localhost:3000 https://foreign.example" },
    { name: "invalid Host path", host: "localhost:3000/path", origin: "http://localhost:3000" },
    { name: "invalid Host credentials", host: "user@localhost:3000", origin: "http://localhost:3000" },
    { name: "invalid Host list", host: "localhost:3000,foreign.example", origin: "http://localhost:3000" },
    {
      name: "forged forwarded authority",
      origin: "https://foreign.example",
      headers: { "x-forwarded-host": "foreign.example", "x-forwarded-proto": "https" },
    },
    {
      name: "forged forwarded scheme",
      origin: "https://localhost:3000",
      headers: { "x-forwarded-proto": "https", forwarded: "host=localhost:3000;proto=https" },
    },
  ];
  let upstreamCalls = 0;
  globalThis.fetch = (async () => {
    upstreamCalls += 1;
    return Response.json({ user_id: "nexuspilot-web", authentication_method: "local_deployment" });
  }) as typeof fetch;
  try {
    for (const item of cases) {
      const headers = new Headers({
        host: item.host ?? "localhost:3000",
        "content-type": "application/json",
        ...item.headers,
      });
      if (item.origin !== undefined) headers.set("origin", item.origin);
      const request = new NextRequest("http://localhost:3000/api/nexus/sessions", {
        method: "POST", headers, body: JSON.stringify({ title: "Rejected creation" }),
      });
      assert.equal((await POST(request, createContext("sessions"))).status, 403, item.name);
    }
    assert.equal(upstreamCalls, 0);
  } finally { globalThis.fetch = originalFetch; }
});

test("returns an explicit unavailable response when principal lookup cannot connect", async () => {
  globalThis.fetch = (async () => { throw new Error("connection refused"); }) as typeof fetch;
  try {
    const response = await GET(new NextRequest("http://localhost/api/nexus/sessions"), createContext("sessions"));
    assert.equal(response.status, 503);
  } finally { globalThis.fetch = originalFetch; }
});

test("rejects unknown or missing access modes instead of treating them as local", async () => {
  try {
    for (const authenticationMethod of [undefined, "anonymous"]) {
      let calls = 0;
      globalThis.fetch = (async () => {
        calls += 1;
        return Response.json({ user_id: "nexuspilot-web", authentication_method: authenticationMethod });
      }) as typeof fetch;
      const response = await GET(new NextRequest("http://localhost/api/nexus/sessions"), createContext("sessions"));
      assert.equal(response.status, 502);
      assert.equal(calls, 1);
    }
  } finally { globalThis.fetch = originalFetch; }
});

test("forwards session revocation with the browser CSRF proof", async () => {
  const upstreamCalls: Array<{ url: string; csrf: string | null; cookie: string | null }> = [];
  globalThis.fetch = (async (input, init) => {
    const headers = new Headers(init?.headers);
    upstreamCalls.push({
      url: String(input),
      csrf: headers.get("x-csrf-token"),
      cookie: headers.get("cookie"),
    });
    return new Response(null, { status: 204 });
  }) as typeof fetch;

  try {
    const response = await DELETE(
      createRequest("auth/sessions/session-1", {
        method: "DELETE",
        headers: {
          cookie: "nexuspilot_session=opaque; nexuspilot_csrf=csrf-value",
          origin: "http://localhost",
        },
      }),
      createContext("auth/sessions/session-1"),
    );

    assert.equal(response.status, 204);
    assert.deepEqual(upstreamCalls, [{
      url: "https://nexus.test/api/v1/auth/sessions/session-1",
      csrf: "csrf-value",
      cookie: "nexuspilot_session=opaque; nexuspilot_csrf=csrf-value",
    }]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects cross-user session, message, and run resources at the proxy boundary", async () => {
  const upstreamUrls: string[] = [];
  globalThis.fetch = (async (input) => {
    const url = String(input);
    upstreamUrls.push(url);
    if (url.endsWith("/messages/foreign-message")) {
      return Response.json({ session_id: "foreign-session" });
    }
    if (url.endsWith("/runs/foreign-run")) {
      return Response.json({ user_id: "another-user" });
    }
    return Response.json({ user_id: "another-user" });
  }) as typeof fetch;

  try {
    const sessionResponse = await GET(
      createRequest("sessions/foreign-session"),
      createContext("sessions/foreign-session"),
    );
    const messageResponse = await GET(
      createRequest("messages/foreign-message"),
      createContext("messages/foreign-message"),
    );
    const runResponse = await GET(
      createRequest("runs/foreign-run"),
      createContext("runs/foreign-run"),
    );

    assert.equal(sessionResponse.status, 404);
    assert.equal(messageResponse.status, 404);
    assert.equal(runResponse.status, 404);
    assert.equal(upstreamUrls.length, 4);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects an oversized declared body before reading or forwarding it", async () => {
  let upstreamCalled = false;
  globalThis.fetch = (async () => {
    upstreamCalled = true;
    return Response.json({});
  }) as typeof fetch;

  try {
    const response = await POST(
      createRequest("responses", {
        method: "POST",
        headers: {
          "content-length": "2000001",
          "content-type": "application/json",
        },
        body: "{}",
      }),
      createContext("responses"),
    );
    assert.equal(response.status, 413);
    assert.equal(upstreamCalled, false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects browser-supplied System Prompt references before forwarding a response", async () => {
  let upstreamCalled = false;
  globalThis.fetch = (async () => {
    upstreamCalled = true;
    return Response.json({});
  }) as typeof fetch;

  try {
    const response = await POST(
      createRequest("responses", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          run_id: "run-1",
          context_source_references: {
            prompt: { template_name: "internal", version_number: 1, variables: {} },
          },
        }),
      }),
      createContext("responses"),
    );

    assert.equal(response.status, 400);
    assert.equal(upstreamCalled, false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("renames an owned session without allowing the browser to change ownership", async () => {
  const upstreamCalls: Array<{ url: string; method: string | undefined; body: BodyInit | null | undefined }> = [];
  globalThis.fetch = (async (input, init) => {
    const url = String(input);
    upstreamCalls.push({ url, method: init?.method, body: init?.body });
    if (url.endsWith("/sessions/session-1") && init?.method === "GET") {
      return Response.json({ session_id: "session-1", user_id: "nexuspilot-web" });
    }
    if (url.endsWith("/sessions/session-1") && init?.method === "PATCH") {
      return Response.json({ session_id: "session-1", user_id: "nexuspilot-web", title: "Renamed" });
    }
    throw new Error(`unexpected upstream request: ${url}`);
  }) as typeof fetch;

  try {
    const response = await PATCH(
      createRequest("sessions/session-1", {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ title: "Renamed" }),
      }),
      createContext("sessions/session-1"),
    );
    assert.equal(response.status, 200);
    assert.equal((await response.json()).title, "Renamed");
    assert.deepEqual(upstreamCalls.map(({ url, method }) => ({ url, method })), [
      { url: "https://nexus.test/api/v1/sessions/session-1", method: "GET" },
      { url: "https://nexus.test/api/v1/sessions/session-1", method: "PATCH" },
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects session lifecycle fields while conversation archiving is paused", async () => {
  let upstreamCalled = false;
  globalThis.fetch = (async () => {
    upstreamCalled = true;
    return Response.json({});
  }) as typeof fetch;

  try {
    const response = await PATCH(
      createRequest("sessions/session-1", {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ title: "Renamed", status: "archived" }),
      }),
      createContext("sessions/session-1"),
    );
    assert.equal(response.status, 400);
    assert.equal(upstreamCalled, false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("checks model invocation ownership before forwarding reasoning history", async () => {
  const upstreamUrls: string[] = [];
  globalThis.fetch = (async (input, init) => {
    const url = String(input);
    upstreamUrls.push(url);
    if (url.endsWith("/attempts/attempt-1") && init?.method === "GET") {
      return Response.json({ attempt_id: "attempt-1", run_id: "run-1" });
    }
    if (url.endsWith("/runs/run-1") && init?.method === "GET") {
      return Response.json({ run_id: "run-1", user_id: "nexuspilot-web" });
    }
    if (url.endsWith("/attempts/attempt-1/reasoning-blocks") && init?.method === "GET") {
      return Response.json([]);
    }
    throw new Error(`unexpected upstream request: ${url}`);
  }) as typeof fetch;

  try {
    const response = await GET(
      createRequest("attempts/attempt-1/reasoning-blocks"),
      createContext("attempts/attempt-1/reasoning-blocks"),
    );
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), []);
    assert.deepEqual(upstreamUrls, [
      "https://nexus.test/api/v1/attempts/attempt-1",
      "https://nexus.test/api/v1/runs/run-1",
      "https://nexus.test/api/v1/attempts/attempt-1/reasoning-blocks",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("forces Context evidence into the user scope and removes System Prompt sources", async () => {
  const upstreamUrls: string[] = [];
  globalThis.fetch = (async (input) => {
    upstreamUrls.push(String(input));
    return Response.json({
      context_build_id: "context-1",
      sources: [
        { source_type: "prompt_release", source_id: "system-prompt-1" },
        { source_type: "message", source_id: "message-1" },
      ],
    });
  }) as typeof fetch;

  try {
    const response = await GET(
      createRequest("context-builds/context-1/evidence?user_id=another-user"),
      createContext("context-builds/context-1/evidence"),
    );

    assert.equal(response.status, 200);
    assert.deepEqual((await response.json()).sources, [
      { source_type: "message", source_id: "message-1" },
    ]);
    assert.deepEqual(upstreamUrls, [
      "https://nexus.test/api/v1/context-builds/context-1/evidence?user_id=nexuspilot-web",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects malformed upstream Context evidence instead of exposing an ambiguous projection", async () => {
  globalThis.fetch = (async () => new Response("not-json", {
    status: 200,
    headers: { "content-type": "application/json" },
  })) as typeof fetch;

  try {
    const response = await GET(
      createRequest("context-builds/context-1/evidence"),
      createContext("context-builds/context-1/evidence"),
    );

    assert.equal(response.status, 502);
    assert.deepEqual(await response.json(), { detail: "上下文证据响应格式无效。" });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects cross-user workflow creation and nested workflow reads", async () => {
  const upstreamUrls: string[] = [];
  globalThis.fetch = (async (input) => {
    const url = String(input);
    upstreamUrls.push(url);
    if (url.endsWith("/agent-workflows/foreign-workflow")) {
      return Response.json({ run_id: "foreign-run" });
    }
    if (url.endsWith("/runs/foreign-run")) {
      return Response.json({ user_id: "another-user" });
    }
    throw new Error(`unexpected upstream request: ${url}`);
  }) as typeof fetch;

  try {
    const createResponse = await POST(
      createRequest("runs/foreign-run/agent-workflows", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ idempotency_key: "workflow-key" }),
      }),
      createContext("runs/foreign-run/agent-workflows"),
    );
    const nodeResponse = await GET(
      createRequest("agent-workflows/foreign-workflow/nodes/node-1"),
      createContext("agent-workflows/foreign-workflow/nodes/node-1"),
    );

    assert.equal(createResponse.status, 404);
    assert.equal(nodeResponse.status, 404);
    assert.deepEqual(upstreamUrls, [
      "https://nexus.test/api/v1/runs/foreign-run",
      "https://nexus.test/api/v1/agent-workflows/foreign-workflow",
      "https://nexus.test/api/v1/runs/foreign-run",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("forwards an owned workflow POST as SSE after Run ownership succeeds", async () => {
  const upstreamCalls: Array<{ url: string; method: string | undefined }> = [];
  globalThis.fetch = (async (input, init) => {
    const url = String(input);
    upstreamCalls.push({ url, method: init?.method });
    if (url.endsWith("/runs/run-1") && init?.method === "GET") {
      return Response.json({ user_id: "nexuspilot-web" });
    }
    if (url.endsWith("/runs/run-1/agent-workflows") && init?.method === "POST") {
      return new Response("id: 1\nevent: agent.workflow.started\ndata: {}\n\n", {
        status: 201,
        headers: { "content-type": "text/event-stream" },
      });
    }
    throw new Error(`unexpected upstream request: ${url}`);
  }) as typeof fetch;

  try {
    const response = await POST(
      createRequest("runs/run-1/agent-workflows", {
        method: "POST",
        headers: { "content-type": "application/json", accept: "text/event-stream" },
        body: JSON.stringify({ idempotency_key: "workflow-key" }),
      }),
      createContext("runs/run-1/agent-workflows"),
    );

    assert.equal(response.status, 201);
    assert.equal(response.headers.get("content-type"), "text/event-stream");
    assert.match(await response.text(), /agent\.workflow\.started/);
    assert.deepEqual(upstreamCalls, [
      { url: "https://nexus.test/api/v1/runs/run-1", method: "GET" },
      { url: "https://nexus.test/api/v1/runs/run-1/agent-workflows", method: "POST" },
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("forwards an empty-body cancel only after Workflow and Run ownership succeed", async () => {
  const upstreamCalls: Array<{ url: string; method: string | undefined; body: BodyInit | null | undefined }> = [];
  globalThis.fetch = (async (input, init) => {
    const url = String(input);
    upstreamCalls.push({ url, method: init?.method, body: init?.body });
    if (url.endsWith("/agent-workflows/workflow-1") && init?.method === "GET") {
      return Response.json({ run_id: "run-1" });
    }
    if (url.endsWith("/runs/run-1") && init?.method === "GET") {
      return Response.json({ user_id: "nexuspilot-web" });
    }
    if (url.endsWith("/agent-workflows/workflow-1/cancel") && init?.method === "POST") {
      return Response.json({ workflow_execution_id: "workflow-1", run_id: "run-1", status: "cancelled" });
    }
    throw new Error(`unexpected upstream request: ${url}`);
  }) as typeof fetch;

  try {
    const response = await POST(
      createRequest("agent-workflows/workflow-1/cancel", { method: "POST" }),
      createContext("agent-workflows/workflow-1/cancel"),
    );

    assert.equal(response.status, 200);
    assert.equal((await response.json()).status, "cancelled");
    assert.deepEqual(upstreamCalls, [
      { url: "https://nexus.test/api/v1/agent-workflows/workflow-1", method: "GET", body: undefined },
      { url: "https://nexus.test/api/v1/runs/run-1", method: "GET", body: undefined },
      { url: "https://nexus.test/api/v1/agent-workflows/workflow-1/cancel", method: "POST", body: undefined },
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("rejects cross-user Workflow cancellation before the mutation is forwarded", async () => {
  const upstreamUrls: string[] = [];
  globalThis.fetch = (async (input, init) => {
    const url = String(input);
    upstreamUrls.push(url);
    if (url.endsWith("/agent-workflows/foreign-workflow") && init?.method === "GET") {
      return Response.json({ run_id: "foreign-run" });
    }
    if (url.endsWith("/runs/foreign-run") && init?.method === "GET") {
      return Response.json({ user_id: "another-user" });
    }
    throw new Error(`unexpected upstream request: ${url}`);
  }) as typeof fetch;

  try {
    const response = await POST(
      createRequest("agent-workflows/foreign-workflow/cancel", { method: "POST" }),
      createContext("agent-workflows/foreign-workflow/cancel"),
    );

    assert.equal(response.status, 404);
    assert.deepEqual(upstreamUrls, [
      "https://nexus.test/api/v1/agent-workflows/foreign-workflow",
      "https://nexus.test/api/v1/runs/foreign-run",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("creates personal API keys without exposing another owner field", async () => {
  const upstreamCalls: Array<{ url: string; method: string | undefined; body: string }> = [];
  globalThis.fetch = (async (input, init) => {
    const url = String(input);
    upstreamCalls.push({
      url,
      method: init?.method,
      body: String(init?.body ?? ""),
    });
    if (url.endsWith("/me/api-keys") && init?.method === "POST") {
      return Response.json({
        api_key_id: "key-1",
        name: "Script",
        masked_key: "np_key-1…1234",
        scopes: ["read"],
        created_at: "2026-10-27T00:00:00Z",
        expires_at: null,
        last_used_at: null,
        revoked_at: null,
        key: "np_key-1.secret",
      }, { status: 201 });
    }
    throw new Error(`unexpected upstream request: ${url}`);
  }) as typeof fetch;

  try {
    const response = await POST(
      createRequest("me/api-keys", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          name: "Script",
          scopes: ["read"],
          expires_at: null,
        }),
      }),
      createContext("me/api-keys"),
    );

    assert.equal(response.status, 201);
    assert.equal((await response.json()).key, "np_key-1.secret");
    assert.deepEqual(upstreamCalls, [{
      url: "https://nexus.test/api/v1/me/api-keys",
      method: "POST",
      body: JSON.stringify({
        name: "Script",
        scopes: ["read"],
        expires_at: null,
      }),
    }]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("keeps legacy Memory browser routes closed after personal settings stops using them", async () => {
  let upstreamCalls = 0;
  globalThis.fetch = (async () => {
    upstreamCalls += 1;
    return Response.json({ detail: "unexpected upstream call" }, { status: 500 });
  }) as typeof fetch;

  try {
    const responses = await Promise.all([
      GET(createRequest("memories"), createContext("memories")),
      POST(createRequest("memories", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ content_text: "not reachable" }),
      }), createContext("memories")),
      PATCH(createRequest("memories/memory-1", {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ content_text: "not reachable" }),
      }), createContext("memories/memory-1")),
      DELETE(createRequest("memories/memory-1", { method: "DELETE" }),
        createContext("memories/memory-1")),
    ]);
    assert.deepEqual(responses.map((response) => response.status), [404, 404, 404, 404]);
    assert.equal(upstreamCalls, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
