type RoutePatternSegment = string | ":id";

type AllowedRoute = {
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  pattern: readonly RoutePatternSegment[];
};

/**
 * Keep the browser-facing proxy limited to the resources used by the first
 * NexusPilot UI. A new upstream endpoint must be added here deliberately so
 * the platform API key cannot become a general-purpose browser proxy.
 */
const ALLOWED_ROUTES: readonly AllowedRoute[] = [
  { method: "GET", pattern: ["me", "operations", "access"] },
  { method: "GET", pattern: ["me", "operations", "overview"] },
  { method: "GET", pattern: ["me", "operations", "applications"] },
  { method: "GET", pattern: ["me", "operations", "runs"] },
  { method: "GET", pattern: ["me", "operations", "pending-run-preview"] },
  { method: "GET", pattern: ["me", "operations", "runs", ":key"] },
  { method: "GET", pattern: ["me", "operations", "pools"] },
  { method: "GET", pattern: ["me", "operations", "pools", ":pool"] },
  { method: "PATCH", pattern: ["me", "operations", "pools", ":pool"] },
  { method: "GET", pattern: ["runs", ":id", "interactions"] },
  { method: "POST", pattern: ["runs", ":id", "interactions", ":id", "reply"] },
  { method: "GET", pattern: ["auth", "registration"] },
  { method: "GET", pattern: ["auth", "password-reset"] },
  { method: "POST", pattern: ["auth", "password-reset", "request"] },
  { method: "POST", pattern: ["auth", "password-reset", "verify"] },
  { method: "POST", pattern: ["auth", "registration", "request"] },
  { method: "POST", pattern: ["auth", "registration", "verify"] },
  { method: "POST", pattern: ["runs", ":id", "user-memories"] },
  { method: "GET", pattern: ["runs", ":id", "memory-changes"] },
  { method: "GET", pattern: ["me", "memory-settings"] },
  { method: "GET", pattern: ["me", "application-login"] },
  { method: "GET", pattern: ["me", "mcp-connections"] },
  { method: "POST", pattern: ["me", "mcp-connections"] },
  { method: "POST", pattern: ["me", "mcp-connections", "discover"] },
  { method: "GET", pattern: ["me", "account-links"] },
  { method: "POST", pattern: ["me", "account-links", "preview"] },
  { method: "POST", pattern: ["me", "account-links", "confirm"] },
  { method: "POST", pattern: ["me", "account-links", "revoke"] },
  { method: "POST", pattern: ["me", "application-login"] },
  { method: "GET", pattern: ["me", "instructions"] },
  { method: "POST", pattern: ["me", "instructions"] },
  { method: "GET", pattern: ["me", "memory-shares"] },
  { method: "POST", pattern: ["me", "memory-shares"] },
  { method: "POST", pattern: ["me", "memory-shares", "revoke"] },
  { method: "GET", pattern: ["me", "shared-memories"] },
  { method: "POST", pattern: ["runs", ":id", "shared-memory-disclosures"] },
  { method: "GET", pattern: ["me", "user-memories"] },
  { method: "POST", pattern: ["me", "user-memories"] },
  { method: "GET", pattern: ["projects", ":id", "memory-settings"] },
  { method: "GET", pattern: ["projects", ":id", "user-memories"] },
  { method: "POST", pattern: ["projects", ":id", "user-memories"] },
  { method: "GET", pattern: ["projects"] },
  { method: "POST", pattern: ["projects"] },
  { method: "GET", pattern: ["projects", ":id"] },
  { method: "PATCH", pattern: ["projects", ":id"] },
  { method: "GET", pattern: ["projects", ":id", "files"] },
  { method: "POST", pattern: ["projects", ":id", "files"] },
  { method: "GET", pattern: ["projects", ":id", "files", ":id", "content"] },
  { method: "POST", pattern: ["projects", ":id", "files", ":id", "materialize"] },
  { method: "POST", pattern: ["projects", ":id", "files", ":id", "attachments"] },
  { method: "GET", pattern: ["projects", ":id", "sessions"] },
  { method: "POST", pattern: ["projects", ":id", "sessions"] },
  { method: "GET", pattern: ["artifacts"] },
  { method: "GET", pattern: ["artifacts", ":id"] },
  { method: "GET", pattern: ["artifacts", ":id", "content"] },
  { method: "GET", pattern: ["agent-workflows", ":id", "nodes", ":id", "claim-sources"] },
  { method: "POST", pattern: ["files"] },
  { method: "GET", pattern: ["files"] },
  { method: "GET", pattern: ["files", "capabilities"] },
  { method: "GET", pattern: ["files", ":id"] },
  { method: "DELETE", pattern: ["files", ":id"] },
  { method: "PUT", pattern: ["files", ":id", "content"] },
  { method: "GET", pattern: ["files", ":id", "content"] },
  { method: "POST", pattern: ["auth", "login"] },
  { method: "POST", pattern: ["auth", "logout"] },
  { method: "GET", pattern: ["auth", "me"] },
  { method: "GET", pattern: ["auth", "profile"] },
  { method: "PATCH", pattern: ["auth", "profile"] },
  { method: "POST", pattern: ["auth", "email", "change"] },
  { method: "GET", pattern: ["auth", "sessions"] },
  { method: "DELETE", pattern: ["auth", "sessions", ":id"] },
  { method: "POST", pattern: ["auth", "sessions", "revoke-all"] },
  { method: "POST", pattern: ["auth", "password", "change"] },
  { method: "GET", pattern: ["me", "api-keys"] },
  { method: "GET", pattern: ["me", "application-keys"] },
  { method: "GET", pattern: ["me", "applications", ":app", "members"] },
  { method: "PUT", pattern: ["me", "applications", ":app", "members"] },
  { method: "POST", pattern: ["me", "applications", ":app", "members", "revoke"] },
  { method: "POST", pattern: ["me", "applications", ":app", "keys"] },
  { method: "DELETE", pattern: ["me", "applications", ":app", "keys", ":key"] },
  { method: "POST", pattern: ["me", "applications", ":app", "keys", ":key", "rotate"] },
  { method: "POST", pattern: ["me", "api-keys"] },
  { method: "DELETE", pattern: ["me", "api-keys", ":id"] },
  { method: "GET", pattern: ["providers"] },
  { method: "GET", pattern: ["models"] },
  { method: "GET", pattern: ["context-builds", ":id", "evidence"] },
  { method: "GET", pattern: ["sessions"] },
  { method: "POST", pattern: ["sessions"] },
  { method: "GET", pattern: ["sessions", ":id"] },
  { method: "PATCH", pattern: ["sessions", ":id"] },
  { method: "GET", pattern: ["sessions", ":id", "messages"] },
  { method: "GET", pattern: ["sessions", ":id", "messages", "full"] },
  { method: "GET", pattern: ["sessions", ":id", "messages", "latest"] },
  { method: "POST", pattern: ["sessions", ":id", "messages"] },
  { method: "POST", pattern: ["sessions", ":id", "turns"] },
  { method: "GET", pattern: ["sessions", ":id", "turns", ":id"] },
  { method: "GET", pattern: ["sessions", ":id", "latest-run"] },
  { method: "GET", pattern: ["messages", ":id"] },
  { method: "POST", pattern: ["runs"] },
  { method: "GET", pattern: ["runs", ":id"] },
  { method: "POST", pattern: ["runs", ":id", "cancel"] },
  { method: "POST", pattern: ["runs", ":id", "agent-workflows"] },
  { method: "GET", pattern: ["runs", ":id", "agent-workflow"] },
  { method: "GET", pattern: ["runs", ":id", "quick-response", "events"] },
  { method: "GET", pattern: ["agent-workflows", ":id"] },
  { method: "POST", pattern: ["agent-workflows", ":id", "cancel"] },
  { method: "GET", pattern: ["agent-workflows", ":id", "result"] },
  { method: "GET", pattern: ["agent-workflows", ":id", "nodes"] },
  { method: "GET", pattern: ["agent-workflows", ":id", "nodes", ":id"] },
  { method: "GET", pattern: ["agent-workflows", ":id", "events"] },
  { method: "POST", pattern: ["responses"] },
  { method: "GET", pattern: ["attempts", ":id", "reasoning-blocks"] },
  { method: "GET", pattern: ["attempts", ":id", "events"] },
];

/**
 * Match a decoded path against fixed shapes, including constrained pool IDs and UUIDs.
 */
function matchesPattern(pathSegments: readonly string[], pattern: readonly RoutePatternSegment[]): boolean {
  return (
    pathSegments.length === pattern.length &&
    pattern.every((segment, index) => {
      if (segment === ":pool") return /^[a-z][a-z0-9_-]{0,63}$/.test(pathSegments[index]);
      if (segment === ":app") return /^[a-z][a-z0-9_]{0,63}$/.test(pathSegments[index]);
      if (segment === ":key") return /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(pathSegments[index]);
      return segment === ":id" || segment === pathSegments[index];
    })
  );
}

/**
 * Check both the HTTP method and exact path shape before a request reaches
 * the authenticated upstream API.
 */
export function isAllowedProxyRoute(
  method: string,
  pathSegments: readonly string[],
): boolean {
  return ALLOWED_ROUTES.some(
    (route) => route.method === method && matchesPattern(pathSegments, route.pattern),
  );
}
