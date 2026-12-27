import type { QuickProgressPage } from "./quick-progress";
import type {
  ApplicationKeyInventory,
  AgentWorkflowCreate,
  AgentWorkflowNodeResult,
  AgentWorkflowResult,
  AgentWorkflowSummary,
  WorkspacePrincipal,
  CursorPage,
  ContextBuildEvidence,
  ConversationTurn,
  Message,
  ModelDirectoryEntry,
  ModelResponseEventPage,
  PersonalApiKey,
  PersonalApiKeyCreated,
  MemoryCommand,
  MemoryPage,
  MemorySettings,
  ProviderCatalog,
  ReasoningBlockSnapshot,
  Run,
  RunDetail,
  Session,
} from "./types";

export const MESSAGE_PAGE_SIZE = 100;

/** Read only the public CSRF cookie to prove a browser script initiated a mutation. */
export function browserCsrfHeaders(): Record<string, string> {
  if (typeof document === "undefined") return {};
  const csrfCookie = document.cookie.split(";").map((entry) => entry.trim())
    .find((entry) => entry.startsWith("nexuspilot_csrf="));
  return csrfCookie ? { "X-CSRF-Token": csrfCookie.slice("nexuspilot_csrf=".length) } : {};
}

export class NexusApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "NexusApiError";
    this.status = status;
  }
}

/**
 * Call the same-origin server proxy so the browser never receives the API key.
 */
export async function nexusFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/nexus/${path.replace(/^\//, "")}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...browserCsrfHeaders(),
      ...init?.headers,
    },
    cache: "no-store",
    credentials: "same-origin",
  });

  if (!response.ok) {
    let message = `NexusPilot API 请求失败（${response.status}）`;
    try {
      const body = (await response.json()) as { detail?: string | { code?: string }; error?: { message?: string } };
      message = typeof body.detail === "string" ? body.detail
        : body.detail?.code ?? body.error?.message ?? message;
    } catch {
      // Keep the stable status message when the upstream body is not JSON.
    }
    throw new NexusApiError(message, response.status);
  }

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** Authenticate a provisioned account and establish server-managed browser cookies. */
export function loginWithPassword(payload: {
  email: string;
  password: string;
  device_name?: string;
}): Promise<WorkspacePrincipal> {
  return nexusFetch<WorkspacePrincipal>("auth/login", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Resolve the backend-selected local owner or authenticated browser identity. */
export function getCurrentWorkspacePrincipal(): Promise<WorkspacePrincipal> {
  return nexusFetch<WorkspacePrincipal>("auth/me");
}

/** Keep the private sign-in address out of the workspace principal and other screens. */
export type AccountProfile = { display_name: string; email: string };

/** Read profile fields only while the signed-in user is viewing their account. */
export function getAccountProfile(signal?: AbortSignal): Promise<AccountProfile> {
  return nexusFetch<AccountProfile>("auth/profile", { signal });
}

/** Change the display name without sending a target user or login credentials. */
export function changeNickname(displayName: string): Promise<AccountProfile> {
  return nexusFetch<AccountProfile>("auth/profile", {
    method: "PATCH",
    body: JSON.stringify({ display_name: displayName }),
  });
}

/** Change both login and recovery address using the current password, not an email code. */
export function changeLoginEmail(
  newEmail: string, confirmation: string, currentPassword: string,
): Promise<AccountProfile> {
  return nexusFetch<AccountProfile>("auth/email/change", {
    method: "POST",
    body: JSON.stringify({
      new_email: newEmail, confirm_email: confirmation, current_password: currentPassword,
    }),
  });
}

/** Revoke the current browser session and expire both authentication cookies. */
export function logoutCurrentUser(): Promise<void> {
  return nexusFetch<void>("auth/logout", { method: "POST" });
}

/** Change only the current browser principal's password; confirmation stays in the form. */
export function changeCurrentPassword(currentPassword: string, newPassword: string): Promise<void> {
  return nexusFetch<void>("auth/password/change", {
    method: "POST",
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });
}

/** Load only credential metadata owned by the browser-authenticated user. */
export function listPersonalApiKeys(offset = 0): Promise<PersonalApiKey[]> {
  return nexusFetch<PersonalApiKey[]>(offset ? `me/api-keys?offset=${offset}` : "me/api-keys");
}

/** Let the current login session determine the complete read-only App inventory. */
export function listApplicationKeys(): Promise<ApplicationKeyInventory[]> {
  return nexusFetch<ApplicationKeyInventory[]>("me/application-keys");
}

/** Create one personal credential; the plaintext response is never persisted by this module. */
export function createPersonalApiKey(payload: {
  name: string;
  scopes: Array<"read" | "execute">;
  expires_at: string | null;
}): Promise<PersonalApiKeyCreated> {
  return nexusFetch<PersonalApiKeyCreated>("me/api-keys", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Revoke one owned personal credential without affecting already-running work. */
export function revokePersonalApiKey(apiKeyId: string): Promise<void> {
  return nexusFetch<void>(`me/api-keys/${encodeURIComponent(apiKeyId)}`, {
    method: "DELETE",
  });
}

/** Build the current-user or explicitly owned project management path without a fake Run. */
function memoryBase(projectId?: string): string {
  return projectId ? `projects/${encodeURIComponent(projectId)}` : "me";
}

/** Read the persisted entry/project memory setting. */
export function getMemorySettings(projectId?: string, entry = "native"): Promise<MemorySettings> {
  return nexusFetch<MemorySettings>(`${memoryBase(projectId)}/memory-settings${entry === "native" ? "" : `?entry=${encodeURIComponent(entry)}`}`);
}

/** Read one bounded management page, including unconfirmed candidates. */
export function listProductMemories(projectId?: string, offset = 0, entry = "native"): Promise<MemoryPage> {
  return nexusFetch<MemoryPage>(`${memoryBase(projectId)}/user-memories?offset=${offset}&limit=20${entry === "native" ? "" : `&entry=${encodeURIComponent(entry)}`}`);
}

/** Submit an explicit versioned user action; no identity or source-trust flags are accepted. */
export async function mutateProductMemory(command: MemoryCommand, projectId?: string, entry = "native"): Promise<unknown> {
  const result = await nexusFetch<{entry_id?: string}>(`${memoryBase(projectId)}/user-memories${entry === "native" ? "" : `?entry=${encodeURIComponent(entry)}`}`, {
    method: "POST",
    body: JSON.stringify({ ...command, scope: projectId ? "project" : "personal" }),
  });
  if (typeof window !== "undefined" && entry === "native" && result.entry_id) {
    window.dispatchEvent(new CustomEvent("nexus-memory-change", {detail: result.entry_id}));
  }
  return result;
}

/**
 * Load the first bounded page of conversations for the sidebar.
 */
export function listSessions(): Promise<CursorPage<Session>> {
  return nexusFetch<CursorPage<Session>>("sessions?limit=50");
}

/**
 * Read provider names reported by the server-side registry.
 */
export function listProviders(signal?: AbortSignal): Promise<ProviderCatalog> {
  return nexusFetch<ProviderCatalog>("providers", { signal });
}

/** Load the stable model directory, optionally restricted to the conversation streaming contract. */
export function listModels(
  signal?: AbortSignal,
  requiresStreaming = true,
): Promise<ModelDirectoryEntry[]> {
  const query = requiresStreaming ? "?requires_streaming=true" : "";
  return nexusFetch<ModelDirectoryEntry[]>(`models${query}`, { signal });
}

/** Read the content-free Context evidence projection for the authenticated user. */
export function getContextBuildEvidence(
  contextBuildId: string,
  signal?: AbortSignal,
): Promise<ContextBuildEvidence> {
  return nexusFetch<ContextBuildEvidence>(
    `context-builds/${encodeURIComponent(contextBuildId)}/evidence`,
    { signal },
  );
}

/**
 * Create a new active session owned by the authenticated identity.
 */
export function createSession(title: string, idempotencyKey?: string): Promise<Session> {
  return nexusFetch<Session>("sessions", {
    method: "POST",
    body: JSON.stringify({ title, ...(idempotencyKey ? { idempotency_key: idempotencyKey } : {}) }),
  });
}

/** Rename one owned active conversation without changing its lifecycle status. */
export function updateSessionTitle(sessionId: string, title: string): Promise<Session> {
  return nexusFetch<Session>(`sessions/${encodeURIComponent(sessionId)}`, {
    method: "PATCH",
    body: JSON.stringify({ title }),
  });
}

/**
 * Load one bounded newest-message page with complete bodies in a single
 * upstream request. The cursor returned by the API points to older rows.
 */
export function listLatestMessagePage(
  sessionId: string,
  cursor?: string | null,
): Promise<CursorPage<Message>> {
  const cursorQuery = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
  return nexusFetch<CursorPage<Message>>(
    `sessions/${encodeURIComponent(sessionId)}/messages/latest?limit=${MESSAGE_PAGE_SIZE}${cursorQuery}`,
  );
}

/**
 * Load one complete message page in sequence order for callers that need to
 * replay the history from its beginning.
 */
export function listMessagePage(
  sessionId: string,
  cursor?: string | null,
): Promise<CursorPage<Message>> {
  const cursorQuery = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
  return nexusFetch<CursorPage<Message>>(
    `sessions/${encodeURIComponent(sessionId)}/messages/full?limit=${MESSAGE_PAGE_SIZE}${cursorQuery}`,
  );
}

/**
 * Restore the newest run detail, including the latest bounded attempt facts.
 */
export function getLatestRun(sessionId: string): Promise<RunDetail> {
  return nexusFetch<RunDetail>(`sessions/${encodeURIComponent(sessionId)}/latest-run`);
}

/**
 * Load a persisted run and its bounded model-attempt snapshot for the inspector.
 */
export function getRun(runId: string, signal?: AbortSignal): Promise<RunDetail> {
  return nexusFetch<RunDetail>(`runs/${encodeURIComponent(runId)}`, { signal });
}

/**
 * Create an auditable run before the model request is sent.
 */
export function createRun(payload: {
  session_id: string;
  user_request: string;
}): Promise<Run> {
  return nexusFetch<Run>("runs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/**
 * Persist a keyed turn, retrying transport/5xx uncertainty once with identical bytes.
 * This retries only the database submission, never a Provider or workflow execution.
 * The key lasts for this call unless supplied by a caller; cross-reload retry is separate.
 */
export async function createConversationTurn(
  sessionId: string,
  payload: { content_text: string; idempotency_key?: string; file_ids?: string[] },
): Promise<ConversationTurn> {
  const path = `sessions/${encodeURIComponent(sessionId)}/turns`;
  const init = {
    method: "POST",
    body: JSON.stringify({ ...payload, idempotency_key: payload.idempotency_key ?? crypto.randomUUID() }),
  };
  try {
    return await nexusFetch<ConversationTurn>(path, init);
  } catch (error) {
    const retryable = error instanceof NexusApiError
      ? error.status >= 500
      : error instanceof TypeError || error instanceof SyntaxError;
    if (!retryable) throw error;
    return nexusFetch<ConversationTurn>(path, init);
  }
}

/** Find a committed submission without resending its content or starting execution. */
export function findConversationTurn(sessionId: string, submissionKey: string): Promise<ConversationTurn> {
  return nexusFetch<ConversationTurn>(
    `sessions/${encodeURIComponent(sessionId)}/turns/${encodeURIComponent(submissionKey)}`,
  );
}

/**
 * Append one immutable message to a persisted conversation.
 */
export function createMessage(
  sessionId: string,
  payload: {
    role: "user" | "assistant";
    content_text: string;
    run_id?: string;
    source_model_attempt_id?: string;
    metadata_json?: Record<string, unknown>;
  },
): Promise<Message> {
  return nexusFetch<Message>(`sessions/${encodeURIComponent(sessionId)}/messages`, {
    method: "POST",
    body: JSON.stringify({ content_type: "text", ...payload }),
  });
}

/** Read authoritative public reasoning blocks for one owned model invocation. */
export function getReasoningBlocks(attemptId: string): Promise<ReasoningBlockSnapshot[]> {
  return nexusFetch<ReasoningBlockSnapshot[]>(
    `attempts/${encodeURIComponent(attemptId)}/reasoning-blocks`,
  );
}

/** Replay a bounded page of committed response events after one acknowledged sequence. */
export function replayModelResponseEvents(
  attemptId: string,
  afterSequence: number,
): Promise<ModelResponseEventPage> {
  return nexusFetch<ModelResponseEventPage>(
    `attempts/${encodeURIComponent(attemptId)}/events?after_sequence=${afterSequence}&limit=100`,
  );
}

/** Convert a failed raw stream response into the same safe API error used by JSON calls. */
async function requireSuccessfulStreamResponse(response: Response): Promise<Response> {
  if (response.ok) return response;
  let message = `NexusPilot API 请求失败（${response.status}）`;
  try {
    const body = (await response.json()) as { detail?: string; error?: { message?: string } };
    message = body.detail ?? body.error?.message ?? message;
  } catch {
    // Preserve the stable status message when an upstream stream error is not JSON.
  }
  throw new NexusApiError(message, response.status);
}

/** Start or idempotently replay one model-only Agent Workflow as a POST SSE stream. */
export async function openAgentWorkflowStream(
  runId: string,
  payload: AgentWorkflowCreate,
  signal?: AbortSignal,
): Promise<Response> {
  const response = await fetch(
    `/api/nexus/runs/${encodeURIComponent(runId)}/agent-workflows`,
    {
      method: "POST",
      headers: { Accept: "text/event-stream", "Content-Type": "application/json", ...browserCsrfHeaders() },
      body: JSON.stringify({ ...payload, stream: true }),
      signal,
      cache: "no-store",
    },
  );
  return requireSuccessfulStreamResponse(response);
}

/** Read a bounded page from the owned response, independent of model attempt IDs. */
export function getQuickResponseEvents(runId: string, afterSequence: number, signal?: AbortSignal) {
  return nexusFetch<QuickProgressPage>(
    `runs/${encodeURIComponent(runId)}/quick-response/events?after_sequence=${afterSequence}`, {signal},
  );
}

/** Discover the single Agent Workflow associated with one owned Run. */
export function getRunAgentWorkflow(runId: string): Promise<AgentWorkflowSummary> {
  return nexusFetch<AgentWorkflowSummary>(
    `runs/${encodeURIComponent(runId)}/agent-workflow`,
  );
}

/** Read the current summary and server versions for one Agent Workflow. */
export function getAgentWorkflowSummary(
  workflowExecutionId: string,
): Promise<AgentWorkflowSummary> {
  return nexusFetch<AgentWorkflowSummary>(
    `agent-workflows/${encodeURIComponent(workflowExecutionId)}`,
  );
}

/** Cancel a newly created Run when preparation was stopped before model dispatch. */
export function cancelPreparedRun(runId: string): Promise<Run> {
  return nexusFetch<Run>(`runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" });
}

/** Durably cancel future nodes for one owned running Agent Workflow. */
export function cancelAgentWorkflow(
  workflowExecutionId: string,
): Promise<AgentWorkflowSummary> {
  return nexusFetch<AgentWorkflowSummary>(
    `agent-workflows/${encodeURIComponent(workflowExecutionId)}/cancel`,
    { method: "POST" },
  );
}

/** Read a workflow snapshot; allow recovery reads to abort on navigation or timeout. */
export function getAgentWorkflowResult(
  workflowExecutionId: string,
  signal?: AbortSignal,
): Promise<AgentWorkflowResult> {
  return nexusFetch<AgentWorkflowResult>(
    `agent-workflows/${encodeURIComponent(workflowExecutionId)}/result`,
    { signal },
  );
}

/** Page complete workflow nodes in durable node-sequence order. */
export function listAgentWorkflowNodes(
  workflowExecutionId: string,
  cursor?: string | null,
): Promise<CursorPage<AgentWorkflowNodeResult>> {
  const cursorQuery = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
  return nexusFetch<CursorPage<AgentWorkflowNodeResult>>(
    `agent-workflows/${encodeURIComponent(workflowExecutionId)}/nodes?limit=50${cursorQuery}`,
  );
}

/** Read one complete node only within its owning Agent Workflow. */
export function getAgentWorkflowNode(
  workflowExecutionId: string,
  nodeExecutionId: string,
): Promise<AgentWorkflowNodeResult> {
  return nexusFetch<AgentWorkflowNodeResult>(
    `agent-workflows/${encodeURIComponent(workflowExecutionId)}/nodes/${encodeURIComponent(nodeExecutionId)}`,
  );
}

/** Replay only already-committed Agent Workflow events after one acknowledged sequence. */
export async function replayAgentWorkflowEvents(
  workflowExecutionId: string,
  afterSequence: number,
  signal?: AbortSignal,
): Promise<Response> {
  const response = await fetch(
    `/api/nexus/agent-workflows/${encodeURIComponent(workflowExecutionId)}/events?after_sequence=${afterSequence}`,
    { headers: { Accept: "text/event-stream" }, signal, cache: "no-store" },
  );
  return requireSuccessfulStreamResponse(response);
}
