import type { AgentWorkflowSummary, Run } from "./types";

export type NexusWorkspaceRoute =
  | { kind: "home" }
  | { kind: "conversation"; sessionId: string }
  | { kind: "run"; runId: string };

type RouteParams = Record<string, string | string[] | undefined>;

/** Resolve native history navigation from its URL, including browser back and forward. */
export function resolveWorkspacePath(pathname: string): NexusWorkspaceRoute {
  const match = /^\/(c|runs)\/([^/]+)\/?$/.exec(pathname);
  if (!match) return { kind: "home" };
  try {
    const id = decodeURIComponent(match[2]);
    return match[1] === "c" ? { kind: "conversation", sessionId: id } : { kind: "run", runId: id };
  } catch {
    return { kind: "home" };
  }
}

/** Return one non-empty dynamic route parameter and reject catch-all arrays. */
function singleParam(value: string | string[] | undefined): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

/** Resolve the dynamic App Router parameters without guessing malformed arrays. */
export function resolveWorkspaceRoute(params: RouteParams): NexusWorkspaceRoute {
  const runId = singleParam(params.runId);
  if (runId) return { kind: "run", runId };

  const sessionId = singleParam(params.sessionId);
  if (sessionId) return { kind: "conversation", sessionId };

  return { kind: "home" };
}

/** Build the stable conversation URL for one persisted Session identifier. */
export function conversationPath(sessionId: string): string {
  return `/c/${encodeURIComponent(sessionId)}`;
}

export type SubmissionSnapshot =
  | Pick<Run, "run_id" | "session_id" | "status">
  | Pick<AgentWorkflowSummary, "run_id" | "workflow_execution_id" | "status">;

/** A durable failed or cancelled turn is restorable even without a final Assistant message. */
export function isPersistedSubmissionTerminal(
  submitted: Pick<Run, "run_id" | "session_id">,
  snapshot: SubmissionSnapshot,
): boolean {
  if (!submitted.session_id || snapshot.run_id !== submitted.run_id) return false;
  if ("workflow_execution_id" in snapshot) {
    return Boolean(snapshot.workflow_execution_id) &&
      ["completed", "failed", "cancelled", "outcome_unknown"].includes(snapshot.status);
  }
  return snapshot.session_id === submitted.session_id &&
    ["completed", "failed", "cancelled"].includes(snapshot.status);
}

/** Replace only the new-chat URL. A late result must not replace another visible conversation. */
export function terminalConversationNavigationTarget(
  currentRoute: NexusWorkspaceRoute,
  sessionId: string,
  hasRestorableTerminalFacts: boolean,
): string | null {
  if (!hasRestorableTerminalFacts || currentRoute.kind !== "home") return null;
  return conversationPath(sessionId);
}

/** Build the stable evidence URL for one persisted Run identifier. */
export function runPath(runId: string): string {
  return `/runs/${encodeURIComponent(runId)}`;
}

/** Build a deterministic key used to deduplicate route restoration work. */
export function workspaceRouteKey(route: NexusWorkspaceRoute): string {
  if (route.kind === "conversation") return `conversation:${route.sessionId}`;
  if (route.kind === "run") return `run:${route.runId}`;
  return "home";
}
