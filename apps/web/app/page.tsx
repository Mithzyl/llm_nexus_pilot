"use client";

import { guardViewUpdate } from "../lib/view-updates";
import { MemoryDisclosurePicker } from "../components/composer/MemoryDisclosurePicker";
import { grantSelectedMemories, type MemoryDisclosureSelection } from "../lib/memory-disclosure";
import { useFileDrop } from "../components/composer/useFileDrop";
import { FileLibrary } from "../components/composer/FileLibrary";
import { ProjectAttachmentPicker, type SelectedProjectFile } from "../components/composer/ProjectAttachmentPicker";
import { ClaimEvidencePanel } from "../components/agent-workflow/ClaimEvidencePanel";
import {
  citationTargetsForContent,
  selectClaimEntries,
  type ClaimCitationTarget,
} from "../lib/claim-evidence";
import { projectWorkspacePath, type ProjectSummary } from "../lib/project-workspace";
import { messageFiles, uploadUserFile, validateUploadFiles, type UserFile } from "../lib/user-files";

import {
  browserCsrfHeaders,
  nexusFetch,
  cancelAgentWorkflow,
  cancelPreparedRun,
  createMessage,
  createConversationTurn,
  findConversationTurn,
  createSession,
  getCurrentWorkspacePrincipal,
  getAgentWorkflowNode,
  getAgentWorkflowResult,
  getAgentWorkflowSummary,
  getContextBuildEvidence,
  getLatestRun,
  getQuickResponseEvents,
  getReasoningBlocks,
  getRun,
  getRunAgentWorkflow,
  listLatestMessagePage,
  listModels,
  listSessions,
  logoutCurrentUser,
  NexusApiError,
  openAgentWorkflowStream,
  replayAgentWorkflowEvents,
  replayModelResponseEvents,
  updateSessionTitle,
} from "../lib/api";
import type {
  AgentWorkflowEvent,
  AgentWorkflowNodeResult,
  AgentWorkflowResult,
  AgentWorkflowSummary,
  ComposerReasoningSelection,
  ContextBuildEvidence,
  Message,
  MessageRole,
  MessageSummary,
  ProviderCatalog,
  ProviderName,
  ReasoningPresentation,
  ReasoningBlockSnapshot,
  Run,
  RunDetail,
  Session,
  WorkspacePrincipal,
} from "../lib/types";
import { readStreamEvents, replayCommittedStreamEvents } from "../lib/sse";
import { readQuickProgress, type QuickDraft } from "../lib/quick-progress";
import { quickModelCallCount, quickResponseUsageFromRun } from "../lib/response-usage";
import {
  applyReasoningStreamEvent,
  isReasoningPresentation,
} from "../lib/reasoning-stream";
import {
  agentStructuredOutputMode,
  createGeneralAgentWorkflowRequest,
  appendAgentWorkflowEvent,
  catchUpAgentEvents,
  readAgentWorkflowEventStream,
  type AgentWorkflowEventState,
} from "../lib/agent-workflow";
import {
  isAgentWorkflowAssistantMessage,
  isAgentWorkflowCancellable,
  cancelledMessageStatusLabel,
} from "../lib/agent-workflow-view";
import {
  hasSavedAssistantForLatestTurn,
  assistantProjectionForLatestTurn,
  isPersistedAgentMessage,
} from "../lib/history";
import {
  AgentWorkflowActivityFeed,
  AgentWorkflowPanel,
  agentWorkflowStatusLabel,
} from "../components/agent-workflow/AgentWorkflowPanel";
import { ModelPicker } from "../components/model-picker/ModelPicker";
import { CompactSelect } from "../components/composer/CompactSelect";
import { ReasoningSettings } from "../components/composer/ReasoningSettings";
import { ReasoningView } from "../components/reasoning/ReasoningView";
import { MarkdownContent } from "../components/markdown/MarkdownContent";
import {
  FilePickerButton,
  PendingUploadFiles,
  pendingUploadFileKey,
} from "../components/composer/FilePickerButton";
import { ContextEvidencePanel } from "../components/context/ContextEvidencePanel";
import { AuthenticationGate } from "../components/auth/AuthenticationGate";
import { PersonalSettingsDialog } from "../components/settings/PersonalSettingsDialog";
import { WorkspaceLinks } from "../components/workspace/WorkspaceShell";
import { MemoryReceipts } from "../components/settings/MemoryReceipts";
import Link from "next/link";
import {
  composerConversationClearance,
  resizeComposerTextarea,
  shouldSendComposerKey,
} from "../lib/composer-layout";
import {
  createReasoningConfiguration,
  resolveReasoningDisplayPolicy,
  type ReasoningDisplayPolicy,
  type ReasoningPresentationCapability,
} from "../lib/reasoning-settings";
import {
  isModelSelectionAllowed,
  modelDirectoryToProviderCatalog,
  resolveModelReasoningSelection,
  resolveInitialModelSelection,
} from "../lib/model-catalog";
import {
  conversationPath,
  isPersistedSubmissionTerminal,
  resolveWorkspacePath,
  terminalConversationNavigationTarget,
  workspaceRouteKey,
  type SubmissionSnapshot,
} from "../lib/routes";
import {
  isPersistedResponseOutputTruncated,
  isResponseOutputTruncated,
  responseMessageMetadata,
} from "../lib/response-outcome";
import {
  clearConversationDraft,
  conversationDraftStorageKey,
  readConversationDraft,
  writeConversationDraft,
} from "../lib/conversation-drafts";
import {
  canCancelRestoredWorkflow,
  isConversationExecutionActive,
  isConversationSyncEvent,
  runWithConversationSubmissionLock,
  type ConversationSyncEvent,
} from "../lib/conversation-submission";
import { repeatableUserPrompt } from "../lib/message-actions";
import { RunArtifacts } from "../components/RunArtifacts";
import { UserInteractions } from "../components/UserInteractions";
import { completedSubmissionSessionId, reconcilePendingSubmissions, finishPendingSubmission, readPendingSubmissions, savePendingSubmission, quickResponseRequest,
  type PendingSubmission } from "../lib/pending-submissions";
import { formatCost, formatDurationMs, formatTokenCount } from "../lib/format";
import {
  filterSessionsByTitle,
  groupSessionsByDate,
  isActiveSessionReadyForSubmission,
  resolveActiveSession,
} from "../lib/session-list";
import { runEvidenceTargetForMessage } from "../lib/run-evidence";
import { usePathname } from "next/navigation";
import { readModelPreference, submissionTarget, writeModelPreference } from "../lib/model-catalog";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { followWorkflowResult } from "../lib/workflow-recovery";
import type { CSSProperties, KeyboardEvent } from "react";

const EMPTY_PROVIDER_CATALOG: ProviderCatalog = {
  providers: [],
  models_by_provider: {},
  reasoning_capabilities_by_provider_model: {},
  reasoning_policies_by_provider_model: {},
};
const EMPTY_AGENT_EVENT_STATE: AgentWorkflowEventState = {
  events: [],
  lastSequence: 0,
  hasGap: false,
};
const PROVIDER_CATALOG_TIMEOUT_MS = 10_000;

type ExecutionMode = "response" | "agent";
type ReviewPolicy = "always" | "on_verification_failure" | "never";
type AgentParallelism = 1 | 2;

type LocalMessage = MessageSummary & {
  metadata_json?: Record<string, unknown> | null;
  local_id: string;
  content: string;
  pending?: boolean;
  saving?: boolean;
  saveFailed?: boolean;
  failed?: boolean;
  cancelled?: boolean;
  cancellationConfirmed?: boolean;
  agentWorkflow?: boolean;
  progress?: string;
  truncated?: boolean;
  reasoningBlocks: ReasoningPresentation[];
};

type ConnectionState = "checking" | "connected" | "unavailable";

type RunEvidenceSnapshot = {
  run: RunDetail;
  workflow: AgentWorkflowSummary | AgentWorkflowResult | null;
  nodes: AgentWorkflowNodeResult[];
  eventState: AgentWorkflowEventState;
  reasoningBlocksByAttemptId: Record<string, ReasoningBlockSnapshot[]>;
  attemptId: string | null;
  usage: { input: number | null; output: number | null; cost: string };
  modelFacts: { provider: string; model: string } | null;
  contextEvidence: ContextBuildEvidence | null;
  contextEvidenceError: string | null;
};

/**
 * Format server timestamps into the compact time label used by the workspace.
 */
function formatTime(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

/** Derive a compact file-type badge without rewriting the original filename. */
function messageFileKind(filename: string): string {
  const match = /\.([a-z0-9]{1,5})$/i.exec(filename);
  return match ? match[1].toUpperCase() : "FILE";
}

/**
 * Calculate a run duration only when both server timestamps are available.
 */
function formatDuration(run: Run | RunDetail | null): string {
  if (!run?.started_at || !run.completed_at) return "待确认";
  const duration = new Date(run.completed_at).getTime() - new Date(run.started_at).getTime();
  return formatDurationMs(duration);
}

/** Keep historical run status in the same language as the rest of the inspector. */
function runStatusLabel(status: Run["status"]): string {
  const labels: Record<Run["status"], string> = {
    pending: "等待执行",
    running: "生成中",
    completed: "已完成",
    failed: "失败",
    cancel_requested: "取消中",
    cancelled: "已取消",
  };
  return labels[status];
}

/** Format restored token usage without inventing values when an attempt is incomplete. */
function formatTokenTotal(usage: { input: number | null; output: number | null } | null): string {
  if (!usage || usage.input === null || usage.output === null) return "—";
  return formatTokenCount(usage.input + usage.output);
}

/**
 * Convert the full persisted API message into a renderable local message.
 */
function messageFromMessage(message: Message): LocalMessage {
  return {
    ...message,
    local_id: message.message_id,
    content_preview: message.content_text?.slice(0, 160) ?? null,
    content: message.content_text ?? "内容已保存为外部产物，请从运行详情查看。",
    agentWorkflow: isPersistedAgentMessage(message),
    truncated: isPersistedResponseOutputTruncated(message.metadata_json),
    reasoningBlocks: (message.reasoning_blocks ?? []).filter((block) =>
      isReasoningPresentation(block),
    ),
  };
}

/**
 * Create an optimistic local message while the durable API write is in flight.
 */
function createLocalMessage(
  role: Exclude<MessageRole, "system" | "tool">,
  content: string,
  runId?: string,
): LocalMessage {
  const now = new Date().toISOString();
  const localId = `local-${crypto.randomUUID()}`;
  return {
    message_id: localId,
    local_id: localId,
    session_id: "local",
    run_id: runId ?? null,
    source_model_attempt_id: null,
    parent_message_id: null,
    role,
    content_type: "text",
    content_preview: content.slice(0, 160),
    content_uri: null,
    sequence: 0,
    token_count: null,
    created_at: now,
    content,
    reasoningBlocks: [],
  };
}

/**
 * Render the workspace and coordinate durable API flow, distinguishing confirmed cancellation
 * from a local response abort whose server-side outcome is not yet known.
 * Save the submitted target and explicit effort, never the pool preview's implicit preference.
 * Keep a confirmed terminal turn addressable even when no Assistant message was produced.
 * A nickname update must not reinitialize drafts or the model selection for the same owner.
 */
export default function Home() {
  const pathname = usePathname();
  const workspaceRoute = resolveWorkspacePath(pathname);
  const currentRouteKey = workspaceRouteKey(workspaceRoute);
  const initialDraftSessionId = workspaceRoute.kind === "conversation"
    ? workspaceRoute.sessionId
    : null;
  const [sessions, setSessions] = useState<Session[]>([]);
  const [routeSession, setRouteSession] = useState<Session | null>(null);
  const [workspacePrincipal, setWorkspacePrincipal] =
    useState<WorkspacePrincipal | null>(null);
  const [authenticationState, setAuthenticationState] = useState<
    "checking" | "authenticated" | "anonymous"
  >("checking");
  const [workspaceAccessError, setWorkspaceAccessError] = useState<string | null>(null);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [activeProject, setActiveProject] = useState<ProjectSummary | null>(null);
  const [focusedClaim, setFocusedClaim] = useState<
    (ClaimCitationTarget & { workflowExecutionId: string }) | null
  >(null);
  const [messages, setMessages] = useState<LocalMessage[]>([]);
  const [providerCatalog, setProviderCatalog] = useState<ProviderCatalog>(
    EMPTY_PROVIDER_CATALOG,
  );
  const [providerCatalogState, setProviderCatalogState] = useState<
    "loading" | "ready" | "error"
  >("loading");
  const [selectedProvider, setSelectedProvider] = useState<ProviderName | "">("");
  const [selectedModel, setSelectedModel] = useState("");
  const [followDefault, setFollowDefault] = useState(false);
  const target = submissionTarget(selectedProvider as ProviderName, selectedModel, followDefault);
  const [pendingUploadFiles, setPendingUploadFiles] = useState<File[]>([]);
  const [pendingProjectFiles, setPendingProjectFiles] = useState<SelectedProjectFile[]>([]);
  const [uploadProgress, setUploadProgress] = useState("");
  const uploadedFileCache = useRef(new Map<string, UserFile>());
  const [runModelFacts, setRunModelFacts] = useState<{ provider: string; model: string } | null>(
    null,
  );
  const [executionMode, setExecutionMode] = useState<ExecutionMode>("response");
  const modeSelectionRevision = useRef(0);

  /** Count reselecting the highlighted button: it is still an explicit choice for the next turn. */
  function chooseExecutionMode(mode: ExecutionMode) {
    modeSelectionRevision.current += 1;
    setExecutionMode(mode);
  }
  const [reviewPolicy, setReviewPolicy] = useState<ReviewPolicy>("always");
  const [maxParallelAgents, setMaxParallelAgents] = useState<AgentParallelism>(1);
  const [reasoningDisplayPolicy, setReasoningDisplayPolicy] =
    useState<ReasoningDisplayPolicy>("hidden");
  const [reasoningEffort, setReasoningEffort] =
    useState<ComposerReasoningSelection>("auto");
  const [draft, setDraft] = useState("");
  const memoryDisclosures = useRef<{sessionId: string | null; items: MemoryDisclosureSelection[]}>({sessionId: null, items: []});
  const [disclosureRevision, setDisclosureRevision] = useState(0);
  useEffect(() => {
    // Switching away and back must not revive a selection hidden by the remounted picker.
    memoryDisclosures.current = {sessionId: activeSessionId, items: []};
  }, [activeSessionId]);
  const [run, setRun] = useState<Run | RunDetail | null>(null);
  const [agentWorkflow, setAgentWorkflow] = useState<
    AgentWorkflowSummary | AgentWorkflowResult | null
  >(null);
  const [workflowAbsentForRunId, setWorkflowAbsentForRunId] = useState<string | null>(null);
  const [agentWorkflowNodes, setAgentWorkflowNodes] = useState<AgentWorkflowNodeResult[]>([]);
  const [reasoningBlocksByAttemptId, setReasoningBlocksByAttemptId] = useState<
    Record<string, ReasoningBlockSnapshot[]>
  >({});
  const [agentEventState, setAgentEventState] = useState<AgentWorkflowEventState>(
    EMPTY_AGENT_EVENT_STATE,
  );
  const [attemptId, setAttemptId] = useState<string | null>(null);
  const [observedQuickCalls, setObservedQuickCalls] = useState<{ runId: string; count: number } | null>(null);
  const [contextEvidenceResult, setContextEvidenceResult] = useState<{
    contextBuildId: string;
    evidence: ContextBuildEvidence | null;
    errorMessage: string | null;
  } | null>(null);
  const [runUsage, setRunUsage] = useState<{ input: number | null; output: number | null; cost: string } | null>(null);
  const [messageCursor, setMessageCursor] = useState<string | null>(null);
  const [hasMoreMessages, setHasMoreMessages] = useState(false);
  const [isLoadingMoreMessages, setIsLoadingMoreMessages] = useState(false);
  const [isInspectorOpen, setIsInspectorOpen] = useState(true);
  const [evidenceTab, setEvidenceTab] = useState<"sources" | "process">("sources");
  const [inspectedRunEvidence, setInspectedRunEvidence] =
    useState<RunEvidenceSnapshot | null>(null);
  const [inspectedRunEvidenceState, setInspectedRunEvidenceState] =
    useState<"idle" | "loading" | "ready" | "error">("idle");
  const [inspectedRunEvidenceError, setInspectedRunEvidenceError] =
    useState<string | null>(null);
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [isPersonalSettingsOpen, setIsPersonalSettingsOpen] = useState(false);
  const [sessionQuery, setSessionQuery] = useState("");
  const [isDark, setIsDark] = useState(false);
  const [isThemeTransitioning, setIsThemeTransitioning] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [isCancellingWorkflow, setIsCancellingWorkflow] = useState(false);
  const [responseCompleted, setResponseCompleted] = useState(false);
  const [assistantSaved, setAssistantSaved] = useState(false);
  const [assistantSaveFailed, setAssistantSaveFailed] = useState(false);
  const [connectionState, setConnectionState] = useState<ConnectionState>("checking");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null);
  const [isRenamingSession, setIsRenamingSession] = useState(false);
  const [sessionTitleDraft, setSessionTitleDraft] = useState("");
  const [isSavingSessionTitle, setIsSavingSessionTitle] = useState(false);
  const [remoteBusySessionIds, setRemoteBusySessionIds] = useState<Set<string>>(
    () => new Set(),
  );
  const [composerClearancePx, setComposerClearancePx] = useState(180);
  const [isComposerMinimized, setIsComposerMinimized] = useState(false);
  const [isComposerAnimating, setIsComposerAnimating] = useState(false);
  const [composerHeight, setComposerHeight] = useState<number | null>(null);
  const conversationScroll = useRef<HTMLDivElement | null>(null);
  const composerWrap = useRef<HTMLDivElement | null>(null);
  const composerRef = useRef<HTMLDivElement | null>(null);
  const composerTextarea = useRef<HTMLTextAreaElement | null>(null);
  const expandedComposerHeight = useRef<number | null>(null);
  const themeTransitionTimer = useRef<number | null>(null);
  const composerAnimationTimer = useRef<number | null>(null);
  const shouldAutoFollowConversation = useRef(true);
  const activeRequestController = useRef<AbortController | null>(null);
  const localExecutions = useRef(new Map<string, {
    current: AbortController | null;
    mode: ExecutionMode;
    preparing: boolean;
    runId?: string;
  }>());
  const restoredRouteKey = useRef<string | null>(null);
  const sessionRestoreRequestId = useRef(0);
  const workflowRestoreRequestId = useRef(0);
  const workflowRecoveryController = useRef<AbortController | null>(null);

  /** Release recovery reads on unmount; this never cancels server-side execution. */
  useEffect(() => () => {
    sessionRestoreRequestId.current += 1;
    workflowRestoreRequestId.current += 1;
    workflowRecoveryController.current?.abort();
    if (themeTransitionTimer.current !== null) window.clearTimeout(themeTransitionTimer.current);
    if (composerAnimationTimer.current !== null) window.clearTimeout(composerAnimationTimer.current);
  }, []);
  const providerCatalogRequestId = useRef(0);
  const providerCatalogRequestController = useRef<AbortController | null>(null);
  const reasoningDisplayPreference = useRef<ReasoningDisplayPolicy | null>(null);
  const draftStorageKey = useRef(conversationDraftStorageKey(initialDraftSessionId));
  const draftValue = useRef("");
  const submissionInProgress = useRef(false);
  const recoveringSubmissions = useRef(new Set<string>());
  const conversationSyncChannel = useRef<BroadcastChannel | null>(null);
  const conversationSyncSenderId = useRef<string | null>(null);
  const remoteBusyTimers = useRef<Map<string, number>>(new Map());
  const activeSessionIdValue = useRef<string | null>(null);
  const isSendingValue = useRef(false);
  const restoreSessionHandler = useRef<(sessionId: string) => Promise<void>>(async () => {});
  const inspectedRunEvidenceRequestId = useRef(0);

  const selectedReasoningCapabilities =
    selectedProvider && selectedModel
      ? providerCatalog.reasoning_capabilities_by_provider_model?.[selectedProvider]?.[
          selectedModel
        ]
      : undefined;
  const selectedReasoningPolicy =
    selectedProvider && selectedModel
      ? providerCatalog.reasoning_policies_by_provider_model?.[selectedProvider]?.[
          selectedModel
        ]
      : undefined;
  // Older catalogs only have the preview policy. It may limit the menu, never force a choice.
  const reasoningOptions = followDefault
    ? providerCatalog.pool_reasoning ?? selectedReasoningPolicy
    : selectedReasoningPolicy;
  const submittedReasoning = createReasoningConfiguration(reasoningEffort, reasoningOptions);
  const latestContextBuildId =
    run && "attempts" in run ? run.attempts.at(-1)?.context_build_id ?? null : null;
  const contextEvidence =
    contextEvidenceResult?.contextBuildId === latestContextBuildId
      ? contextEvidenceResult.evidence
      : null;
  const contextEvidenceError =
    contextEvidenceResult?.contextBuildId === latestContextBuildId
      ? contextEvidenceResult.errorMessage
      : null;

  const contextEvidenceState = !latestContextBuildId
    ? "empty"
    : contextEvidenceResult?.contextBuildId !== latestContextBuildId
      ? "loading"
      : contextEvidenceError
        ? "error"
        : "ready";

  const isInspectingHistoricalRun = inspectedRunEvidenceState !== "idle";
  const evidenceRun = isInspectingHistoricalRun ? inspectedRunEvidence?.run ?? null : run;
  const evidenceWorkflow = isInspectingHistoricalRun
    ? inspectedRunEvidence?.workflow ?? null
    : agentWorkflow;
  const evidenceWorkflowNodes = useMemo(
    () => isInspectingHistoricalRun
      ? inspectedRunEvidence?.nodes ?? []
      : agentWorkflowNodes,
    [agentWorkflowNodes, inspectedRunEvidence?.nodes, isInspectingHistoricalRun],
  );
  const evidenceClaimEntries = useMemo(
    () => selectClaimEntries(evidenceWorkflowNodes),
    [evidenceWorkflowNodes],
  );
  const currentClaimEntries = useMemo(
    () => selectClaimEntries(agentWorkflowNodes),
    [agentWorkflowNodes],
  );
  const evidenceClaimCount = evidenceWorkflow ? evidenceClaimEntries.length : 0;
  const visibleSessions = filterSessionsByTitle(sessions, sessionQuery);
  const sessionGroups = groupSessionsByDate(visibleSessions);
  const evidenceEventState = isInspectingHistoricalRun
    ? inspectedRunEvidence?.eventState ?? EMPTY_AGENT_EVENT_STATE
    : agentEventState;
  const evidenceReasoningBlocks = isInspectingHistoricalRun
    ? inspectedRunEvidence?.reasoningBlocksByAttemptId ?? {}
    : reasoningBlocksByAttemptId;
  const evidenceAttemptId = isInspectingHistoricalRun
    ? inspectedRunEvidence?.attemptId ?? null
    : attemptId;
  const quickCallCount = quickModelCallCount(evidenceRun, isInspectingHistoricalRun ? null : observedQuickCalls);
  const evidenceUsage = isInspectingHistoricalRun
    ? inspectedRunEvidence?.usage ?? null
    : runUsage;
  const evidenceModelFacts = isInspectingHistoricalRun
    ? inspectedRunEvidence?.modelFacts ?? null
    : runModelFacts;
  /** Keep empty-state placeholders out of the inspector without changing layout rules. */
  const isEvidenceEmpty =
    !evidenceRun && !evidenceWorkflow && !isSending && !isInspectingHistoricalRun;
  const displayedContextEvidence = isInspectingHistoricalRun
    ? inspectedRunEvidence?.contextEvidence ?? null
    : contextEvidence;
  const displayedContextEvidenceError = isInspectingHistoricalRun
    ? inspectedRunEvidence?.contextEvidenceError ?? null
    : contextEvidenceError;
  const displayedContextEvidenceState = isInspectingHistoricalRun
    ? inspectedRunEvidenceState === "loading"
      ? "loading"
      : inspectedRunEvidence?.contextEvidenceError
        ? "error"
        : inspectedRunEvidence?.contextEvidence
          ? "ready"
          : "empty"
    : contextEvidenceState;

  useEffect(() => {
    let isMounted = true;
    void getCurrentWorkspacePrincipal()
      .then((principal) => {
        if (!isMounted) return;
        setWorkspacePrincipal(principal);
        setAuthenticationState("authenticated");
      })
      .catch((error) => {
        if (!isMounted) return;
        setWorkspacePrincipal(null);
        if (!(error instanceof NexusApiError) || error.status !== 401) {
          setWorkspaceAccessError(error instanceof Error ? error.message : "无法确认工作台访问方式。");
        }
        setAuthenticationState("anonymous");
      });
    return () => {
      isMounted = false;
    };
  }, []);

  useEffect(() => {
    const savedTheme = window.localStorage.getItem("nexuspilot-theme");
    // localStorage is the explicitly local theme preference; sync it once after hydration.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setIsDark(savedTheme === "dark");
  }, []);

  const workspaceUserId = workspacePrincipal?.user_id;

  useEffect(() => {
    if (!workspaceUserId) return;
    if (draftValue.current) return;
    draftStorageKey.current = conversationDraftStorageKey(initialDraftSessionId, workspaceUserId);
    const restoredDraft = readConversationDraft(window.sessionStorage, draftStorageKey.current);
    draftValue.current = restoredDraft;
    setDraft(restoredDraft);
  }, [workspaceUserId, initialDraftSessionId]);

  useEffect(() => {
    conversationSyncSenderId.current = crypto.randomUUID();
    if (!("BroadcastChannel" in window)) return;
    const channel = new BroadcastChannel("nexuspilot:conversation-sync");
    const busyTimers = remoteBusyTimers.current;
    conversationSyncChannel.current = channel;
    channel.onmessage = (event: MessageEvent<unknown>) => {
      if (!isConversationSyncEvent(event.data)) return;
      const syncEvent = event.data;
      if (syncEvent.senderId === conversationSyncSenderId.current) return;
      const sessionId = syncEvent.sessionId;
      const previousTimer = remoteBusyTimers.current.get(sessionId);
      if (previousTimer !== undefined) window.clearTimeout(previousTimer);
      setRemoteBusySessionIds((current) => {
        const next = new Set(current);
        if (syncEvent.type === "submission-started") next.add(sessionId);
        else next.delete(sessionId);
        return next;
      });
      if (syncEvent.type === "submission-started") {
        const timer = window.setTimeout(() => {
          remoteBusyTimers.current.delete(sessionId);
          setRemoteBusySessionIds((current) => {
            const next = new Set(current);
            next.delete(sessionId);
            return next;
          });
        }, 660_000);
        remoteBusyTimers.current.set(sessionId, timer);
        return;
      }
      remoteBusyTimers.current.delete(sessionId);
      if (activeSessionIdValue.current === sessionId && !isSendingValue.current) {
        void restoreSessionHandler.current(sessionId);
      }
    };
    return () => {
      channel.close();
      conversationSyncChannel.current = null;
      for (const timer of busyTimers.values()) window.clearTimeout(timer);
      busyTimers.clear();
    };
  }, []);

  useEffect(() => {
    if (!latestContextBuildId) return;
    const controller = new AbortController();
    void getContextBuildEvidence(latestContextBuildId, controller.signal)
      .then((evidence) => {
        setContextEvidenceResult({
          contextBuildId: latestContextBuildId,
          evidence,
          errorMessage: null,
        });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setContextEvidenceResult({
            contextBuildId: latestContextBuildId,
            evidence: null,
            errorMessage:
              error instanceof Error ? error.message : "上下文证据暂不可用。",
          });
        }
      });
    return () => controller.abort();
  }, [latestContextBuildId]);

  useEffect(() => {
    const scrollContainer = conversationScroll.current;
    if (!scrollContainer) return;
    /** Leave room above the composer when receipts arrive after the last message was laid out. */
    const followLastReply = () => {
      if (shouldAutoFollowConversation.current) scrollContainer.scrollTop = scrollContainer.scrollHeight;
    };
    followLastReply();
    const lastMessage = scrollContainer.lastElementChild;
    if (!lastMessage || messages.length === 0) return;
    const observer = new ResizeObserver(followLastReply);
    observer.observe(lastMessage);
    return () => observer.disconnect();
  }, [messages, composerClearancePx]);

  useEffect(() => {
    const modelAttemptIds = Array.from(
      new Set(
        agentWorkflowNodes.flatMap((node) => node.evidence.model_attempt_ids),
      ),
    );
    if (modelAttemptIds.length === 0) return;
    let isCurrent = true;
    void Promise.all(
      modelAttemptIds.map(async (modelAttemptId) => [
        modelAttemptId,
        (await getReasoningBlocks(modelAttemptId)).filter((block) =>
          isReasoningPresentation(block),
        ),
      ] as const),
    )
      .then((entries) => {
        if (isCurrent) setReasoningBlocksByAttemptId(Object.fromEntries(entries));
      })
      .catch(() => {
        if (isCurrent) setReasoningBlocksByAttemptId({});
      });
    return () => {
      isCurrent = false;
    };
  }, [agentWorkflowNodes]);

  useEffect(() => {
    window.localStorage.setItem("nexuspilot-theme", isDark ? "dark" : "light");
  }, [isDark]);

  useEffect(() => {
    const textarea = composerTextarea.current;
    if (!textarea) return;
    // Restored drafts should render at their final height immediately; only
    // active editing needs the growth animation.
    resizeComposerTextarea(textarea, document.activeElement === textarea);
  }, [draft, authenticationState, isComposerMinimized]);

  useEffect(() => {
    let active = true;
    let retryTimer: number | null = null;
    let cleanup: (() => void) | null = null;
    const attach = () => {
      if (!active) return;
      const composer = composerRef.current;
      if (!composer) {
        // The Composer mounts after authentication; retry without changing the
        // effect dependency shape during development.
        retryTimer = window.setTimeout(attach, 50);
        return;
      }
      const remeasure = () => {
        if (!active) return;
        const textarea = composerTextarea.current;
        if (textarea) resizeComposerTextarea(textarea, document.activeElement === textarea);
      };
      const frame = window.requestAnimationFrame(remeasure);
      const settleTimer = window.setTimeout(remeasure, 300);
      let lastWidth = composer.getBoundingClientRect().width;
      const observer = new ResizeObserver(() => {
        const width = composer.getBoundingClientRect().width;
        if (Math.abs(width - lastWidth) < 1) return;
        lastWidth = width;
        remeasure();
      });
      observer.observe(composer);
      window.addEventListener("resize", remeasure);
      if (document.fonts) void document.fonts.ready.then(remeasure);
      cleanup = () => {
        window.cancelAnimationFrame(frame);
        window.clearTimeout(settleTimer);
        observer.disconnect();
        window.removeEventListener("resize", remeasure);
      };
    };
    attach();
    return () => {
      active = false;
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      cleanup?.();
    };
  }, []);

  useEffect(() => {
    if (composerAnimationTimer.current === null) return;
    window.clearTimeout(composerAnimationTimer.current);
    composerAnimationTimer.current = null;
    setIsComposerAnimating(false);
    setComposerHeight(null);
  }, [draft]);

  useEffect(() => {
    const composerElement = composerWrap.current;
    if (!composerElement) return;

    /** Keep the last message actions scrollable above the full current Composer height. */
    const updateConversationClearance = () => {
      setComposerClearancePx(
        composerConversationClearance(composerElement.getBoundingClientRect().height),
      );
    };
    updateConversationClearance();
    const composerResizeObserver = new ResizeObserver(updateConversationClearance);
    composerResizeObserver.observe(composerElement);
    return () => composerResizeObserver.disconnect();
  }, [authenticationState]);

  useEffect(() => {
    const mobileQuery = window.matchMedia("(max-width: 880px)");
    /** Keep the detail overlay closed on narrow screens while preserving desktop visibility. */
    const syncInspectorVisibility = () => setIsInspectorOpen(!mobileQuery.matches);
    // The media query is the source of truth for the initial responsive panel state.
    syncInspectorVisibility();
    mobileQuery.addEventListener("change", syncInspectorVisibility);
    return () => mobileQuery.removeEventListener("change", syncInspectorVisibility);
  }, []);

  useEffect(() => {
    if (authenticationState !== "authenticated") return;
    let isMounted = true;
    void listSessions()
      .then((sessionPage) => {
        if (!isMounted) return;
        setSessions(sessionPage.items.filter((session) => session.status === "active"));
        setConnectionState("connected");
      })
      .catch((error: unknown) => {
        if (!isMounted) return;
        setConnectionState("unavailable");
        setErrorMessage(error instanceof Error ? error.message : "无法连接 NexusPilot API");
      });

    return () => {
      isMounted = false;
    };
  }, [authenticationState]);

  /**
   * Start one bounded provider-catalog request and invalidate any older request.
   * The timeout prevents a stalled upstream connection from leaving the selector
   * in a permanent loading state.
   */
  const startProviderCatalogRequest = useCallback(() => {
    providerCatalogRequestController.current?.abort();
    const controller = new AbortController();
    providerCatalogRequestController.current = controller;
    const requestId = providerCatalogRequestId.current + 1;
    providerCatalogRequestId.current = requestId;
    const timeoutId = window.setTimeout(
      () => controller.abort(),
      PROVIDER_CATALOG_TIMEOUT_MS,
    );
    return { controller, requestId, timeoutId };
  }, []);

  /** Apply the model-matched default or a safe compatible form of the user's explicit preference. */
  const applyReasoningDisplayPolicyForModel = useCallback((
    presentation: ReasoningPresentationCapability,
  ) => {
    setReasoningDisplayPolicy(
      resolveReasoningDisplayPolicy(presentation, reasoningDisplayPreference.current),
    );
  }, []);

  /** Initialize a fixed model's policy or leave the pool's actual member free to choose its own. */
  const applyInitialModelSelection = useCallback((catalog: ProviderCatalog) => {
    const preferred = workspaceUserId
      ? readModelPreference(window.localStorage, workspaceUserId) : null;
    const initialSelection = resolveInitialModelSelection(catalog, preferred);
    setSelectedProvider(initialSelection.provider);
    setSelectedModel(initialSelection.model);
    setFollowDefault(Boolean(initialSelection.followDefault));
    if (!initialSelection.provider || !initialSelection.model) {
      applyReasoningDisplayPolicyForModel("none");
      return;
    }
    const initialReasoningPolicy =
      catalog.reasoning_policies_by_provider_model?.[initialSelection.provider]?.[
        initialSelection.model
      ];
    setReasoningEffort(initialReasoningPolicy
      ? resolveModelReasoningSelection(initialReasoningPolicy, "auto", initialSelection.followDefault)
      : "auto");
    const initialReasoningCapabilities =
      catalog.reasoning_capabilities_by_provider_model?.[initialSelection.provider]?.[
        initialSelection.model
      ];
    applyReasoningDisplayPolicyForModel(
      initialReasoningCapabilities?.presentation ?? "none",
    );
  }, [
    workspaceUserId,
    applyReasoningDisplayPolicyForModel,
    setReasoningEffort,
    setSelectedModel,
    setSelectedProvider,
    setFollowDefault,
  ]);

  /** Record an explicit display preference so model switches do not silently increase disclosure. */
  function handleReasoningDisplayPolicyChange(policy: ReasoningDisplayPolicy) {
    reasoningDisplayPreference.current = policy;
    setReasoningDisplayPolicy(policy);
  }

  /** Retry the catalog without restoring an obsolete automatic target after a read failure. */
  async function loadProviderCatalog() {
    const { controller, requestId, timeoutId } = startProviderCatalogRequest();
    setProviderCatalogState("loading");
    try {
      const modelDirectory = await listModels(controller.signal);
      const catalog = modelDirectoryToProviderCatalog(modelDirectory);
      if (providerCatalogRequestId.current !== requestId) return;
      setProviderCatalog(catalog);
      applyInitialModelSelection(catalog);
      setProviderCatalogState("ready");
    } catch {
      if (providerCatalogRequestId.current !== requestId) return;
      setProviderCatalog(EMPTY_PROVIDER_CATALOG);
      setSelectedProvider("");
      setSelectedModel("");
      setFollowDefault(false);
      setReasoningDisplayPolicy("hidden");
      setProviderCatalogState("error");
    } finally {
      window.clearTimeout(timeoutId);
      if (providerCatalogRequestController.current === controller) {
        providerCatalogRequestController.current = null;
      }
    }
  }

  /** Add newly selected files without duplicating the same browser-local file identity. */
  function handlePendingFilesSelected(files: File[]) {
    try { validateUploadFiles([...pendingUploadFiles, ...files]); }
    catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "文件不符合要求。");
      return;
    }
    setPendingUploadFiles((currentFiles) => {
      const currentFileKeys = new Set(currentFiles.map(pendingUploadFileKey));
      const nextFiles = [...currentFiles];
      for (const file of files) {
        const fileKey = pendingUploadFileKey(file);
        if (currentFileKeys.has(fileKey)) continue;
        currentFileKeys.add(fileKey);
        nextFiles.push(file);
      }
      return nextFiles;
    });
    setErrorMessage(null);
  }

  const fileDrop = useFileDrop(handlePendingFilesSelected, isSending);

  /** Remove a pending selection; persisted leftovers remain explicitly manageable in My Files. */
  function handlePendingFileRemove(fileKey: string) {
    uploadedFileCache.current.delete(fileKey);
    setPendingUploadFiles((currentFiles) =>
      currentFiles.filter((file) => pendingUploadFileKey(file) !== fileKey),
    );
  }

  useEffect(() => {
    if (authenticationState !== "authenticated") return;
    const { controller, requestId, timeoutId } = startProviderCatalogRequest();
    void listModels(controller.signal)
      .then((modelDirectory) => {
        if (providerCatalogRequestId.current !== requestId) return;
        const catalog = modelDirectoryToProviderCatalog(modelDirectory);
        setProviderCatalog(catalog);
        applyInitialModelSelection(catalog);
        setProviderCatalogState("ready");
      })
      .catch(() => {
        if (providerCatalogRequestId.current !== requestId) return;
        setProviderCatalog(EMPTY_PROVIDER_CATALOG);
        setSelectedProvider("");
        setSelectedModel("");
        setFollowDefault(false);
        setReasoningDisplayPolicy("hidden");
        setProviderCatalogState("error");
      })
      .finally(() => {
        window.clearTimeout(timeoutId);
        if (providerCatalogRequestController.current === controller) {
          providerCatalogRequestController.current = null;
        }
      });
    return () => {
      controller.abort();
      providerCatalogRequestId.current += 1;
    };
  }, [applyInitialModelSelection, authenticationState, startProviderCatalogRequest]);

  const activeSession = useMemo(
    () => resolveActiveSession(sessions, activeSessionId, routeSession),
    [activeSessionId, sessions, routeSession],
  );

  useEffect(() => {
    const projectId = activeSession?.project_id;
    if (!projectId) return;
    const controller = new AbortController();
    void nexusFetch<ProjectSummary>(`projects/${encodeURIComponent(projectId)}`, {
      signal: controller.signal,
    }).then((project) => {
      if (!controller.signal.aborted) setActiveProject(project);
    }).catch(() => {
      if (!controller.signal.aborted) {
        setActiveProject({ project_id: projectId, project_name: "所属项目" });
      }
    });
    return () => controller.abort();
  }, [activeSession?.project_id]);
  const conversationProject = activeSession?.project_id
    && activeProject?.project_id === activeSession.project_id
    ? activeProject
    : null;
  const conversationStatus: { label: string; tone: "muted" | "running" | "danger" } =
    isInspectingHistoricalRun
      ? { label: "历史回复", tone: "muted" }
      : assistantSaveFailed
        ? { label: "保存失败", tone: "danger" }
        : isSending || run?.status === "running"
          ? { label: "生成中", tone: "running" }
          : agentWorkflow?.status === "failed" || run?.status === "failed"
            ? { label: "运行失败", tone: "danger" }
            : agentWorkflow?.status === "outcome_unknown"
              ? { label: "结果待确认", tone: "danger" }
              : run?.status === "cancelled"
                ? { label: "已取消", tone: "muted" }
                : responseCompleted && !assistantSaved
                  ? { label: "待保存", tone: "running" }
                  : activeSession
                    ? { label: "已保存", tone: "muted" }
                    : { label: "新会话", tone: "muted" };
  const conversationInitial = activeSession?.title?.trim().slice(0, 1).toUpperCase() || "N";

  const isActiveSessionBusyInAnotherTab = Boolean(
    activeSessionId && remoteBusySessionIds.has(activeSessionId),
  );
  const isPersistedConversationExecutionActive = Boolean(
    activeSessionId && isConversationExecutionActive({
      run,
      workflowStatus: agentWorkflow?.status ?? null,
      messages,
      workflowAbsentForRunId,
    }),
  );
  const isConversationSubmissionBlocked =
    isActiveSessionBusyInAnotherTab || isPersistedConversationExecutionActive;
  const canStopRestoredQuickRun = Boolean(run && workflowAbsentForRunId === run.run_id &&
    ["pending", "running", "cancel_requested"].includes(run.status));
  const canStopRestoredAgent = canCancelRestoredWorkflow(run?.run_id ?? null, agentWorkflow);
  const showStopAction = isSending || canStopRestoredQuickRun || canStopRestoredAgent;
  const runningAgent = canStopRestoredAgent ? agentWorkflow : null;

  const lastAssistantMessage = [...messages].reverse().find((message) => message.role === "assistant");

  /** Save the current draft and restore the draft belonging to the next conversation route. */
  function switchDraftContext(sessionId: string | null) {
    const nextStorageKey = conversationDraftStorageKey(sessionId, workspacePrincipal?.user_id);
    if (draftStorageKey.current !== nextStorageKey) {
      writeConversationDraft(window.sessionStorage, draftStorageKey.current, draftValue.current);
    }
    draftStorageKey.current = nextStorageKey;
    const restoredDraft = readConversationDraft(window.sessionStorage, nextStorageKey);
    draftValue.current = restoredDraft;
    setDraft(restoredDraft);
  }

  /** Update the visible draft and its tab-local recovery copy together. */
  function updateDraft(nextDraft: string) {
    draftValue.current = nextDraft;
    setDraft(nextDraft);
    writeConversationDraft(window.sessionStorage, draftStorageKey.current, nextDraft);
  }

  /** Remove the submitted draft only after the current User Message is durable. */
  function clearCommittedDraft() {
    clearConversationDraft(window.sessionStorage, draftStorageKey.current);
    draftValue.current = "";
    setDraft("");
  }

  /** Publish a bounded same-session refresh hint without transferring message content. */
  function publishConversationSyncEvent(
    type: ConversationSyncEvent["type"],
    sessionId: string,
  ) {
    const senderId = conversationSyncSenderId.current;
    if (!senderId) return;
    conversationSyncChannel.current?.postMessage({ type, sessionId, senderId });
  }

  /** Restore final-attempt identity and accumulated quick file-tool usage from persisted facts. */
  function restoreRunFacts(runDetail: RunDetail | null) {
    setRun(runDetail);
    const latestAttempt = runDetail?.attempts.at(-1);
    setAttemptId(latestAttempt?.attempt_id ?? null);
    if (latestAttempt) {
      setRunUsage(quickResponseUsageFromRun(runDetail!));
      setRunModelFacts({ provider: latestAttempt.provider, model: latestAttempt.model });
    } else if (runDetail) {
      setRunUsage({ input: null, output: null, cost: String(runDetail.cost_used ?? "—") });
      setRunModelFacts(null);
    } else {
      setRunUsage(null);
      setRunModelFacts(null);
    }
  }

  /** Invalidate stale workflow reads and clear projections without changing the current Run. */
  function resetAgentWorkflowFacts() {
    workflowRecoveryController.current?.abort();
    workflowRecoveryController.current = null;
    workflowRestoreRequestId.current += 1;
    setAgentWorkflow(null);
    setWorkflowAbsentForRunId(null);
    setAgentWorkflowNodes([]);
    setReasoningBlocksByAttemptId({});
    setAgentEventState(EMPTY_AGENT_EVENT_STATE);
  }

  /** Insert or replace one complete node while preserving durable node-sequence order. */
  function mergeAgentWorkflowNode(node: AgentWorkflowNodeResult) {
    setAgentWorkflowNodes((current) =>
      [...current.filter((item) => item.node_execution_id !== node.node_execution_id), node].sort(
        (left, right) => left.node_sequence - right.node_sequence,
      ),
    );
  }

  /** Apply persisted metrics and answer state, including server-confirmed cancellation. */
  function applyAgentWorkflowResult(result: AgentWorkflowResult, assistantLocalId?: string) {
    setAgentWorkflow((current) =>
      current && current.snapshot_version > result.snapshot_version ? current : result,
    );
    setAgentWorkflowNodes(result.nodes);
    setRunUsage({
      input: result.aggregate_usage.input_tokens,
      output: result.aggregate_usage.output_tokens,
      cost: String(result.aggregate_usage.estimated_cost),
    });
    setAttemptId(result.completion?.model_attempt_ids.at(-1) ?? null);

    if (!assistantLocalId) return;
    if (["pending", "running", "waiting_for_input"].includes(result.status)) return;
    const finalText = result.final_output?.final_text ?? "";
    const isCompleted = result.status === "completed" && finalText.length > 0;
    setResponseCompleted(isCompleted);
    setAssistantSaved(Boolean(result.final_output?.assistant_message_id));
    setAssistantSaveFailed(isCompleted && !result.final_output?.assistant_message_id);
    setMessages((current) =>
      current.map((message) =>
        message.local_id === assistantLocalId
          ? {
              ...message,
              content: finalText || (result.status === "cancelled" ? "工作流已取消，未生成最终回答。"
                : message.content || "工作流没有生成可用的最终回答。"),
              content_preview: finalText || message.content_preview,
              pending: false,
              saving: false,
              failed: result.status === "failed" || result.status === "outcome_unknown",
              cancelled: result.status === "cancelled",
              cancellationConfirmed: result.status === "cancelled",
              saveFailed: isCompleted && !result.final_output?.assistant_message_id,
            }
          : message,
      ),
    );
    if (result.error) setErrorMessage(result.error.public_message);
  }

  /** Observe an owned reply across model/tool rounds; terminal state comes from the Run and history. */
  function followQuickResponse(
    runId: string, requestId: number, assistantLocalId?: string,
    onSnapshot?: (snapshot: SubmissionSnapshot) => void,
  ) {
    const recovery = new AbortController();
    workflowRecoveryController.current = recovery;
    let draft: QuickDraft | undefined;
    const retryNotice = "暂时无法更新回复进度，正在重新读取，请勿重复提交。";
    void followWorkflowResult({
      signal: recovery.signal,
      intervalMs: 750,
      read: signal => getRun(runId, signal),
      apply: async (updatedRun, signal) => {
        if (workflowRestoreRequestId.current !== requestId) return;
        onSnapshot?.(updatedRun);
        setRun(updatedRun);
        if (!["pending", "running", "cancel_requested"].includes(updatedRun.status)) {
          if (updatedRun.session_id) void restoreSessionHandler.current(updatedRun.session_id);
          return;
        }
        if (!assistantLocalId || updatedRun.status === "cancel_requested") return;
        try {
          draft = await readQuickProgress(runId, draft, after => getQuickResponseEvents(runId, after, signal));
        } catch (error) {
          // A prepared turn or a legacy inline response may have no durable submission yet.
          if (!draft && error instanceof NexusApiError && error.status === 404) return;
          throw error;
        }
        if (workflowRestoreRequestId.current !== requestId || signal.aborted) return;
        setErrorMessage(current => current === retryNotice ? null : current);
        const {text, attemptId, toolCount, status} = draft;
        if (attemptId) setAttemptId(attemptId);
        const progress = status === "queued" ? "排队中" : status === "waiting_for_input" ? "等待你的回复"
          : toolCount ? `已调用 ${toolCount} 次工具 · 生成中` : "生成中";
        setMessages(current => current.map(message =>
          message.local_id === assistantLocalId && message.pending
            ? {...message, content: text, content_preview: text, progress} : message));
      },
      onError: () => {
        if (workflowRestoreRequestId.current === requestId) setErrorMessage(retryNotice);
      },
    });
  }

  /** Restore execution facts without letting a late terminal read overwrite a new mode choice. */
  async function restoreAgentWorkflowForRun(
    runId: string,
    assistantLocalId?: string,
    onSnapshot?: (snapshot: SubmissionSnapshot) => void,
    selectionAtStart = modeSelectionRevision.current,
  ) {
    resetAgentWorkflowFacts();
    const requestId = workflowRestoreRequestId.current;
    let summary: AgentWorkflowSummary;
    try {
      summary = await getRunAgentWorkflow(runId);
      if (workflowRestoreRequestId.current !== requestId) return;
    } catch (error) {
      if (workflowRestoreRequestId.current !== requestId) return;
      if (error instanceof NexusApiError && error.status === 404) {
        setWorkflowAbsentForRunId(runId);
        // Quick-response cleanup may commit after an abort is observed in the browser.
        // Restoring a running Run must keep observing it instead of freezing on that read.
        const quickRun = await getRun(runId);
        if (workflowRestoreRequestId.current !== requestId) return;
        onSnapshot?.(quickRun);
        setRun(quickRun);
        if (["pending", "running", "cancel_requested"].includes(quickRun.status)) {
          setExecutionMode("response");
          followQuickResponse(runId, requestId, assistantLocalId, onSnapshot);
        } else if (assistantLocalId && quickRun.session_id && quickRun.status === "completed") {
          // The answer may have committed between reading the message page and discovering its Run.
          void restoreSessionHandler.current(quickRun.session_id);
        } else if (assistantLocalId && ["cancelled", "failed"].includes(quickRun.status)) {
          const cancelled = quickRun.status === "cancelled";
          const content = cancelled ? "本次执行已停止，未生成最终回答。" : "本次执行失败，未生成最终回答。请查看运行详情。";
          setMessages(current => current.map(message => message.local_id === assistantLocalId && message.pending
            ? {...message, content, pending: false, cancelled, failed: !cancelled, cancellationConfirmed: cancelled}
            : message));
        }
        return;
      }
      setErrorMessage(error instanceof Error ? error.message : "无法读取 Agent Workflow。");
      return;
    }

    if (isAgentWorkflowCancellable(summary.status) ||
        selectionAtStart === modeSelectionRevision.current) setExecutionMode("agent");
    onSnapshot?.(summary);
    setAgentWorkflow(summary);
    setMessages((current) => current.map((message) =>
      message.local_id === assistantLocalId
        || isAgentWorkflowAssistantMessage(message, runId)
        ? { ...message, agentWorkflow: true,
            ...(message.local_id === assistantLocalId && isAgentWorkflowCancellable(summary.status)
              ? {pending: true, failed: false} : {}) }
        : message,
    ));
    let restoredEvents = EMPTY_AGENT_EVENT_STATE;
    try {
      restoredEvents = await catchUpAgentEvents(summary.workflow_execution_id, restoredEvents,
        after => replayAgentWorkflowEvents(summary.workflow_execution_id, after));
      if (workflowRestoreRequestId.current !== requestId) return;
      setAgentEventState(restoredEvents);
    } catch (error) {
      if (workflowRestoreRequestId.current !== requestId) return;
      setErrorMessage(
        `工作流事件回放不可用，当前以查询快照为准：${error instanceof Error ? error.message : "未知错误"}`,
      );
    }

    try {
      const result = await getAgentWorkflowResult(summary.workflow_execution_id);
      if (workflowRestoreRequestId.current !== requestId) return;
      onSnapshot?.(result);
      applyAgentWorkflowResult(result, assistantLocalId);
      if (!["pending", "running", "waiting_for_input"].includes(result.status)) {
        const updatedRun = await getRun(runId);
        if (workflowRestoreRequestId.current === requestId) setRun(updatedRun);
        return;
      }
    } catch (error) {
      if (workflowRestoreRequestId.current !== requestId) return;
      setErrorMessage(
        `工作流摘要已恢复，但完整节点暂不可用：${error instanceof Error ? error.message : "未知错误"}`,
      );
    }
    if (workflowRestoreRequestId.current !== requestId) return;
    const recovery = new AbortController();
    workflowRecoveryController.current = recovery;
    void followWorkflowResult({
      signal: recovery.signal,
      read: (signal) => getAgentWorkflowResult(summary.workflow_execution_id, signal),
      apply: async (result, signal) => {
        if (workflowRestoreRequestId.current !== requestId) return;
        // Apply the durable answer even when event replay is temporarily unavailable.
        onSnapshot?.(result);
        applyAgentWorkflowResult(result, assistantLocalId);
        setErrorMessage((current) => current === "暂时无法更新执行进度，正在重试读取；请勿重复提交。" ? null : current);
        try {
          restoredEvents = await catchUpAgentEvents(summary.workflow_execution_id, restoredEvents,
            after => replayAgentWorkflowEvents(summary.workflow_execution_id, after, signal));
          if (workflowRestoreRequestId.current !== requestId) return;
          setAgentEventState(restoredEvents);
        } catch (error) {
          if (signal.aborted || workflowRestoreRequestId.current !== requestId) return;
          setErrorMessage(`执行结果已更新，过程记录暂不可用：${error instanceof Error ? error.message : "未知错误"}`);
        }
        if (!["pending", "running", "waiting_for_input"].includes(result.status)) {
          const updatedRun = await getRun(runId);
          if (workflowRestoreRequestId.current === requestId) setRun(updatedRun);
        }
      },
      onError: (error) => {
        if (workflowRestoreRequestId.current === requestId) {
          if (error instanceof NexusApiError && [401, 403, 404].includes(error.status)) {
            recovery.abort();
            setErrorMessage("无法继续读取执行结果，请确认登录状态和访问权限。");
            return;
          }
          setErrorMessage("暂时无法更新执行进度，正在重试读取；请勿重复提交。");
        }
      },
    });
  }

  /**
   * Start the general tool loop with the submitted target, optional effort and review policy;
   * Follow a finite Worker acknowledgement or inline stream through saved results;
   * never duplicate the backend-created final Message when the connection ends.
   */
  async function executeAgentWorkflow(
    createdRun: Run,
    assistantMessage: LocalMessage,
    isCurrent: () => boolean,
    executionRequest: { current: AbortController | null },
    preparedPayload?: Parameters<typeof openAgentWorkflowStream>[1],
  ): Promise<AgentWorkflowResult> {
    if (isCurrent()) resetAgentWorkflowFacts();
    const binding = {
      ...target,
      structured_output_mode: followDefault ? "prompted_json" as const : agentStructuredOutputMode(selectedProvider as ProviderName),
      timeout_seconds: 60,
    };
    const controller = new AbortController();
    executionRequest.current = controller;
    if (isCurrent()) activeRequestController.current = controller;
    const response = await openAgentWorkflowStream(
      createdRun.run_id,
      preparedPayload ?? createGeneralAgentWorkflowRequest({
        binding,
        reviewPolicy,
        maxParallelAgents,
        idempotencyKey: crypto.randomUUID(),
        reasoning: submittedReasoning,
      }),
      controller.signal,
    );

    let observedEvents = EMPTY_AGENT_EVENT_STATE;
    await readAgentWorkflowEventStream(
      response,
      async (event: AgentWorkflowEvent) => {
        if (!isCurrent()) return;
        observedEvents = appendAgentWorkflowEvent(observedEvents, event);
        setAgentEventState(observedEvents);
        if (event.event_type === "agent.answer.delta") return;
        if (event.event_type === "agent.workflow.started") {
          try {
            const summary = await getAgentWorkflowSummary(event.workflow_execution_id);
            if (isCurrent()) setAgentWorkflow(summary);
          } catch (error) {
            if (isCurrent()) setErrorMessage(
              `工作流已启动，但摘要暂不可用：${error instanceof Error ? error.message : "未知错误"}`,
            );
          }
        } else {
          setAgentWorkflow((current) =>
            current
              ? {
                  ...current,
                  status: event.workflow_status,
                  current_stage:
                    typeof event.public_payload.node_key === "string"
                      ? event.public_payload.node_key
                      : current.current_stage,
                }
              : current,
          );
        }

        if (
          event.node_execution_id &&
          event.event_type !== "agent.node.started"
        ) {
          try {
            const node = await getAgentWorkflowNode(
                event.workflow_execution_id,
                event.node_execution_id,
              );
            if (isCurrent()) mergeAgentWorkflowNode(node);
          } catch (error) {
            if (isCurrent()) setErrorMessage(
              `工作流仍在运行，但节点证据暂不可用：${error instanceof Error ? error.message : "未知错误"}`,
            );
          }
        }
      },
      { requireTerminalEvent: false },
    );

    const summary = await getRunAgentWorkflow(createdRun.run_id);
    let result = await getAgentWorkflowResult(summary.workflow_execution_id);
    const updatedRun = await getRun(createdRun.run_id);
    if (isCurrent()) {
      applyAgentWorkflowResult(result, assistantMessage.local_id);
      setRun(updatedRun);
    }
    // Worker acknowledgement is not completion: retain this submission's stop target
    // and request identity until terminal persistence, or detach without cancelling the worker.
    if (["pending", "running", "waiting_for_input", "cancel_requested"].includes(result.status)) {
      const terminal = await followWorkflowResult({
        signal: controller.signal,
        read: signal => getAgentWorkflowResult(summary.workflow_execution_id, signal),
        apply: async (current, signal) => {
          result = current;
          if (!isCurrent()) return;
          applyAgentWorkflowResult(current, assistantMessage.local_id);
          // Worker POST only acknowledges admission. Observe the very same finite log as on reload.
          try {
            observedEvents = await catchUpAgentEvents(summary.workflow_execution_id, observedEvents,
              after => replayAgentWorkflowEvents(summary.workflow_execution_id, after, signal));
            if (isCurrent()) setAgentEventState(observedEvents);
          } catch (error) {
            if (!signal.aborted && isCurrent()) setErrorMessage(
              `执行结果已更新，过程记录暂不可用：${error instanceof Error ? error.message : "未知错误"}`,
            );
          }
        },
        onError: error => {
          if (!isCurrent()) return;
          if (error instanceof NexusApiError && [401, 403, 404].includes(error.status)) controller.abort();
          setErrorMessage("暂时无法更新执行进度，请检查登录状态；后台任务不会因此被取消。");
        },
      });
      if (terminal && isCurrent()) {
        const terminalRun = await getRun(createdRun.run_id);
        if (isCurrent()) setRun(terminalRun);
      }
    }
    return result;
  }

  /**
   * Load one immutable conversation history and either its latest or explicitly requested Run.
   * Ignore late reads after another conversation, Run route or submission replaces this view.
   * Restore route identity separately from the sidebar page so project ownership survives refresh.
   * Capture the mode choice before any reads; late history cannot override the next draft.
   * Restored cancellation is confirmed by the persisted Run, not a local response abort.
   */
  async function restoreSession(
    sessionId: string, requestedRun?: RunDetail | null,
    onSnapshot?: (snapshot: SubmissionSnapshot) => void,
  ) {
    const requestId = ++sessionRestoreRequestId.current;
    const selectionAtStart = modeSelectionRevision.current;
    detachSubmissionView();
    const nextDraftStorageKey = conversationDraftStorageKey(sessionId, workspacePrincipal?.user_id);
    if (draftStorageKey.current !== nextDraftStorageKey) switchDraftContext(sessionId);
    setErrorMessage(null);
    setActiveSessionId(sessionId);
    setActiveProject(null);
    setFocusedClaim(null);
    setIsSidebarOpen(false);
    setRun(null);
    resetAgentWorkflowFacts();
    setResponseCompleted(false);
    setAssistantSaved(false);
    setAssistantSaveFailed(false);
    setRunUsage(null);
    setRunModelFacts(null);
    setAttemptId(null);
    setMessageCursor(null);
    setHasMoreMessages(false);
    try {
      const [page, latestRun, restoredSession] = await Promise.all([
        listLatestMessagePage(sessionId),
        requestedRun !== undefined
          ? Promise.resolve(requestedRun)
          : getLatestRun(sessionId).catch((error: unknown) => {
              if (error instanceof NexusApiError && error.status === 404) return null;
              throw error;
            }),
        nexusFetch<Session>(`sessions/${encodeURIComponent(sessionId)}`),
      ]);
      if (sessionRestoreRequestId.current !== requestId) return;
      setRouteSession(restoredSession);
      setSessions((current) => current.some(
        (session) => session.session_id === restoredSession.session_id,
      )
        ? current.map((session) => (
            session.session_id === restoredSession.session_id ? restoredSession : session
          ))
        : [restoredSession, ...current]);
      const restoredMessages = page.items.map(messageFromMessage);
      const projection = assistantProjectionForLatestTurn(page.items, latestRun);
      const pendingAssistant = projection
        ? { ...createLocalMessage("assistant", projection.content, projection.runId),
            pending: projection.pending, failed: projection.failed, cancelled: projection.cancelled,
            cancellationConfirmed: projection.cancelled }
        : null;
      setMessages(pendingAssistant ? [...restoredMessages, pendingAssistant] : restoredMessages);
      setMessageCursor(page.next_cursor);
      setHasMoreMessages(page.has_more);
      restoreRunFacts(latestRun);
      const hasPersistedAssistant = hasSavedAssistantForLatestTurn(page.items);
      setResponseCompleted(hasPersistedAssistant);
      setAssistantSaved(hasPersistedAssistant);
      if (latestRun) {
        await restoreAgentWorkflowForRun(
          latestRun.run_id,
          pendingAssistant?.local_id,
          onSnapshot,
          selectionAtStart,
        );
      }
      if (sessionRestoreRequestId.current !== requestId) return;
      const localExecution = localExecutions.current.get(sessionId);
      if (localExecution) {
        // Returning to an in-tab execution must restore Stop, not only the busy label.
        activeRequestController.current = localExecution.current;
        setExecutionMode(localExecution.mode);
        setIsSending(true);
      }
    } catch (error) {
      if (sessionRestoreRequestId.current !== requestId) return;
      setErrorMessage(error instanceof Error ? error.message : "无法读取会话消息");
      setMessages([]);
      setMessageCursor(null);
      setHasMoreMessages(false);
      if (requestedRun !== undefined) restoreRunFacts(requestedRun);
    }
  }

  /** Query the exact saved turn, preserving unknown submissions without starting any execution. */
  async function reconcileSavedSubmissions(records: PendingSubmission[]) {
    if (!workspacePrincipal) return [];
    return reconcilePendingSubmissions(window.localStorage, workspacePrincipal.user_id, records,
      async record => {
        try { return (await findConversationTurn(record.sessionId!, record.turnKey)).run.status; }
        catch (error) {
          if (error instanceof NexusApiError && error.status === 404) return null;
          throw error;
        }
      });
  }

  /** Recover the original submission. Only a definite missing receipt permits a keyed write. */
  async function recoverPendingSubmission(pending: PendingSubmission) {
    if (recoveringSubmissions.current.has(pending.id)) return;
    recoveringSubmissions.current.add(pending.id);
    const initialView = sessionRestoreRequestId.current;
    try {
      let saved = pending;
      if (!saved.sessionId) {
        const session = await createSession(saved.input.slice(0, 42), saved.sessionKey);
        saved = { ...saved, sessionId: session.session_id };
        savePendingSubmission(window.localStorage, saved);
      }
      const sessionId = saved.sessionId!;
      const turn = await findConversationTurn(sessionId, saved.turnKey).catch(error => {
        if (!(error instanceof NexusApiError && error.status === 404)) throw error;
        return createConversationTurn(sessionId, {
          content_text: saved.input, file_ids: saved.fileIds, idempotency_key: saved.turnKey,
        });
      });
      const runId = turn.run.run_id;
      /** Forget only this exact submission when its authoritative terminal snapshot is visible. */
      function confirm(snapshot: SubmissionSnapshot) {
        if (isPersistedSubmissionTerminal({run_id: runId, session_id: sessionId}, snapshot)) {
          finishPendingSubmission(window.localStorage, saved.owner, saved.id);
        }
      }
      confirm(turn.run);
      let admitted = turn.run.status !== "pending";
      if (!admitted) {
        // A queued response and a prepared, not yet submitted turn may both show a pending Run.
        try {
          if (saved.mode === "quick") await getQuickResponseEvents(runId, 0);
          else await getRunAgentWorkflow(runId);
          admitted = true;
        } catch (error) {
          if (!(error instanceof NexusApiError && error.status === 404)) throw error;
        }
      }
      if (sessionRestoreRequestId.current === initialView) {
        restoredRouteKey.current = workspaceRouteKey({kind: "conversation", sessionId});
        window.history.replaceState(null, "", conversationPath(sessionId));
        if (admitted) await restoreSession(sessionId, undefined, confirm);
      }
      if (admitted) return;
      await grantSelectedMemories(runId, saved.memoryDisclosures ?? []);
      if (saved.mode === "quick") {
        const response = await fetch("/api/nexus/responses", {
          method: "POST", headers: {"Content-Type": "application/json", ...browserCsrfHeaders()},
          body: JSON.stringify(quickResponseRequest(saved, turn.run.run_id, turn.message.message_id)),
        });
        if (!response.ok) throw new Error(`原请求恢复失败（${response.status}）`);
        await response.body?.cancel();
      } else {
        const response = await openAgentWorkflowStream(runId, saved.workflow);
        await response.body?.cancel();
      }
      // Once admitted, detach the transport and observe the same durable events as a normal reload.
      if (sessionRestoreRequestId.current === initialView) await restoreSession(sessionId, undefined, confirm);
    } catch (error) {
      if (sessionRestoreRequestId.current === initialView || activeSessionIdValue.current === pending.sessionId) {
        setErrorMessage(`原请求尚未确认，请勿重复提交。${error instanceof Error ? error.message : "恢复失败"}`);
      }
    } finally { recoveringSubmissions.current.delete(pending.id); }
  }

  /** Leave the running request alive while releasing controls for another conversation. */
  function detachSubmissionView() {
    activeRequestController.current = null;
    submissionInProgress.current = false;
    setIsSending(false);
    setIsCancellingWorkflow(false);
    setUploadProgress("");
  }

  /** Return the inspector to live workbench facts without changing any execution state. */
  function showCurrentRunEvidence() {
    inspectedRunEvidenceRequestId.current += 1;
    setInspectedRunEvidence(null);
    setInspectedRunEvidenceError(null);
    setInspectedRunEvidenceState("idle");
  }

  /** Switch history without remounting the workspace or resetting sidebar scroll and model selection. */
  async function handleSelectSession(sessionId: string) {
    if (activeSessionId === sessionId) return;
    setPendingUploadFiles([]);
    setPendingProjectFiles([]);
    uploadedFileCache.current.clear();
    showCurrentRunEvidence();
    switchDraftContext(sessionId);
    restoredRouteKey.current = workspaceRouteKey({ kind: "conversation", sessionId });
    window.history.pushState(null, "", conversationPath(sessionId));
    await restoreSession(sessionId);
  }

  /** Restore the requested owned Run, ignoring older navigation reads that arrive later. */
  async function restoreRunRoute(runId: string) {
    const requestId = ++sessionRestoreRequestId.current;
    showCurrentRunEvidence();
    setErrorMessage(null);
    setIsInspectorOpen(true);
    setActiveSessionId(null);
    setMessages([]);
    setMessageCursor(null);
    setHasMoreMessages(false);
    restoreRunFacts(null);
    resetAgentWorkflowFacts();
    try {
      const runDetail = await getRun(runId);
      if (sessionRestoreRequestId.current !== requestId) return;
      if (runDetail.session_id) {
        await restoreSession(runDetail.session_id, runDetail);
        return;
      }

      restoreRunFacts(runDetail);
      await restoreAgentWorkflowForRun(runDetail.run_id);
    } catch (error) {
      if (sessionRestoreRequestId.current !== requestId) return;
      setErrorMessage(error instanceof Error ? error.message : "无法读取运行详情");
    }
  }

  /**
   * Continue the explicit cursor pagination instead of silently dropping
   * messages after the first server page.
   */
  async function handleLoadMoreMessages() {
    if (!activeSessionId || !messageCursor || isLoadingMoreMessages) return;
    setIsLoadingMoreMessages(true);
    try {
      const page = await listLatestMessagePage(activeSessionId, messageCursor);
      setMessages((current) => [...page.items.map(messageFromMessage), ...current]);
      setMessageCursor(page.next_cursor);
      setHasMoreMessages(page.has_more);
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "无法继续读取会话消息");
    } finally {
      setIsLoadingMoreMessages(false);
    }
  }

  /**
   * Invalidate previous reads and reset the view without deleting any persisted session.
   */
  function resetConversationView() {
    sessionRestoreRequestId.current += 1;
    detachSubmissionView();
    showCurrentRunEvidence();
    setActiveSessionId(null);
    setMessages([]);
    setRun(null);
    resetAgentWorkflowFacts();
    setAttemptId(null);
    setRunUsage(null);
    setRunModelFacts(null);
    setResponseCompleted(false);
    setAssistantSaved(false);
    setAssistantSaveFailed(false);
    setMessageCursor(null);
    setHasMoreMessages(false);
    setErrorMessage(null);
    setIsSidebarOpen(false);
  }

  /** Navigate to the stable empty-workspace route without deleting persisted data. */
  function handleNewConversation() {
    setPendingUploadFiles([]);
    setPendingProjectFiles([]);
    uploadedFileCache.current.clear();
    switchDraftContext(null);
    restoredRouteKey.current = "home";
    window.history.pushState(null, "", "/");
    resetConversationView();
  }

  /** Keep browser history navigation synchronized with persisted Session and Run facts. */
  useEffect(() => {
    if (authenticationState !== "authenticated") return;
    let disposed = false;
    const restoreFrame = window.requestAnimationFrame(() => { void restorePendingRoute(); });
    /** Reconcile saved identities; restore finished home submissions without starting them again. */
    async function restorePendingRoute() {
      if (restoredRouteKey.current === currentRouteKey) return;
      try {
        const candidates = workspacePrincipal ? readPendingSubmissions(
          window.localStorage, workspacePrincipal.user_id,
        ).filter((item) => workspaceRoute.kind === "home" ||
          (workspaceRoute.kind === "conversation" && item.sessionId === workspaceRoute.sessionId)) : [];
        const remaining = await reconcileSavedSubmissions(candidates);
        const pending = remaining[0];
        if (disposed) return;
        restoredRouteKey.current = currentRouteKey;
        if (pending) { void recoverPendingSubmission(pending); return; }
        const completedSessionId = completedSubmissionSessionId(candidates, remaining);
        if (workspaceRoute.kind === "home" && completedSessionId) {
          restoredRouteKey.current = workspaceRouteKey({kind: "conversation", sessionId: completedSessionId});
          window.history.replaceState(null, "", conversationPath(completedSessionId));
          void restoreSession(completedSessionId);
          return;
        }
      } catch (error) {
        if (disposed) return;
        setErrorMessage(error instanceof Error ? error.message : "待恢复请求不可用");
        return;
      }
      setPendingUploadFiles([]);
      setPendingProjectFiles([]);
      uploadedFileCache.current.clear();

      if (workspaceRoute.kind === "home") {
        switchDraftContext(null);
        resetConversationView();
        return;
      }
      if (workspaceRoute.kind === "conversation") {
        void restoreSession(workspaceRoute.sessionId);
        return;
      }
      void restoreRunRoute(workspaceRoute.runId);
    }
    return () => { disposed = true; window.cancelAnimationFrame(restoreFrame); };
    // The stable route key is the intended reload trigger; state setters and helpers are local.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authenticationState, currentRouteKey]);

  useEffect(() => {
    activeSessionIdValue.current = activeSessionId;
    isSendingValue.current = isSending;
    restoreSessionHandler.current = restoreSession;
  });

  /**
   * Read an immutable evidence snapshot without mutating the active conversation or Workflow stream.
   * Partial evidence failures remain scoped to the inspector and never replace workbench errors.
   */
  async function readRunEvidenceSnapshot(runId: string): Promise<RunEvidenceSnapshot> {
    const runDetail = await getRun(runId);
    let workflow: AgentWorkflowSummary | AgentWorkflowResult | null = null;
    let nodes: AgentWorkflowNodeResult[] = [];
    let eventState = EMPTY_AGENT_EVENT_STATE;

    try {
      const summary = await getRunAgentWorkflow(runId);
      workflow = summary;
      try {
        const replay = await replayAgentWorkflowEvents(summary.workflow_execution_id, 0);
        await readAgentWorkflowEventStream(
          replay,
          (event) => {
            eventState = appendAgentWorkflowEvent(eventState, event);
          },
          { requireTerminalEvent: false },
        );
      } catch {
        // The result snapshot below remains authoritative when public event replay is unavailable.
      }
      try {
        const result = await getAgentWorkflowResult(summary.workflow_execution_id);
        workflow = result;
        nodes = result.nodes;
      } catch {
        // A running Workflow may expose only its summary until the bounded result is readable.
      }
    } catch (error) {
      if (!(error instanceof NexusApiError && error.status === 404)) throw error;
    }

    const latestAttempt = runDetail.attempts.at(-1) ?? null;
    const attemptIds = Array.from(new Set([
      ...nodes.flatMap((node) => node.evidence.model_attempt_ids),
      ...(latestAttempt ? [latestAttempt.attempt_id] : []),
    ]));
    const reasoningEntries = await Promise.all(
      attemptIds.map(async (modelAttemptId) => {
        try {
          const blocks = (await getReasoningBlocks(modelAttemptId)).filter((block) =>
            isReasoningPresentation(block),
          );
          return [modelAttemptId, blocks] as const;
        } catch {
          return [modelAttemptId, []] as const;
        }
      }),
    );

    const contextBuildId = latestAttempt?.context_build_id ?? null;
    let snapshotContextEvidence: ContextBuildEvidence | null = null;
    let snapshotContextEvidenceError: string | null = null;
    if (contextBuildId) {
      try {
        snapshotContextEvidence = await getContextBuildEvidence(contextBuildId);
      } catch (error) {
        snapshotContextEvidenceError =
          error instanceof Error ? error.message : "上下文证据暂不可用。";
      }
    }

    const workflowResult = workflow && "nodes" in workflow ? workflow : null;
    return {
      run: runDetail,
      workflow,
      nodes,
      eventState,
      reasoningBlocksByAttemptId: Object.fromEntries(reasoningEntries),
      attemptId:
        workflowResult?.completion?.model_attempt_ids.at(-1) ?? latestAttempt?.attempt_id ?? null,
      usage: workflowResult
        ? {
            input: workflowResult.aggregate_usage.input_tokens,
            output: workflowResult.aggregate_usage.output_tokens,
            cost: String(workflowResult.aggregate_usage.estimated_cost),
          }
        : {
            input: latestAttempt?.input_tokens ?? null,
            output: latestAttempt?.output_tokens ?? null,
            cost: String(latestAttempt?.estimated_cost ?? runDetail.cost_used ?? "—"),
          },
      modelFacts: latestAttempt
        ? { provider: latestAttempt.provider, model: latestAttempt.model }
        : null,
      contextEvidence: snapshotContextEvidence,
      contextEvidenceError: snapshotContextEvidenceError,
    };
  }

  /** Open evidence for the clicked Assistant response without changing the workspace route. */
  async function handleOpenRunEvidence(message: LocalMessage, tab: "sources" | "process" = "process") {
    const targetRunId = runEvidenceTargetForMessage(message);
    setFocusedClaim(null);
    setEvidenceTab(tab);
    setIsInspectorOpen(true);
    if (!targetRunId) {
      setInspectedRunEvidenceError("这条回复没有关联可读取的运行证据。");
      setInspectedRunEvidenceState("error");
      return;
    }

    const requestId = inspectedRunEvidenceRequestId.current + 1;
    inspectedRunEvidenceRequestId.current = requestId;
    setInspectedRunEvidence(null);
    setInspectedRunEvidenceError(null);
    setInspectedRunEvidenceState("loading");
    try {
      const snapshot = await readRunEvidenceSnapshot(targetRunId);
      if (inspectedRunEvidenceRequestId.current !== requestId) return;
      setInspectedRunEvidence(snapshot);
      setInspectedRunEvidenceState("ready");
    } catch (error) {
      if (inspectedRunEvidenceRequestId.current !== requestId) return;
      setInspectedRunEvidenceError(
        error instanceof Error ? error.message : "无法读取这条回复的运行证据。",
      );
      setInspectedRunEvidenceState("error");
    }
  }

  /**
   * Return the inspector to the loaded current Workflow before focusing one persisted claim.
   * Incrementing the request id also ignores any older independent evidence read still in flight.
   */
  function handleOpenCitation(target: ClaimCitationTarget) {
    if (
      !agentWorkflow
      || !currentClaimEntries.some((entry) => (
        entry.nodeId === target.nodeId && entry.claim.claim_key === target.claimKey
      ))
    ) {
      setErrorMessage("这条引用缺少可定位的当前运行来源。");
      return;
    }
    showCurrentRunEvidence();
    setEvidenceTab("sources");
    setIsInspectorOpen(true);
    setFocusedClaim({
      ...target,
      workflowExecutionId: agentWorkflow.workflow_execution_id,
    });
  }

  /**
   * Copy assistant text through the browser clipboard and provide visible feedback.
   */
  async function handleCopy(message: LocalMessage) {
    await navigator.clipboard.writeText(message.content);
    setCopiedMessageId(message.local_id);
    window.setTimeout(() => setCopiedMessageId(null), 1400);
  }

  /** Restore the prompt paired with one Assistant response without submitting or mutating history. */
  function handleRepeatQuestion(message: LocalMessage) {
    const prompt = repeatableUserPrompt(messages, message.local_id);
    if (prompt === null) {
      setErrorMessage("找不到这条回复对应的用户问题。");
      return;
    }
    updateDraft(prompt);
    if (!isComposerMinimized) {
      window.requestAnimationFrame(() => composerTextarea.current?.focus());
      return;
    }
    // The saved expanded height belongs to the old draft. Expand from the new
    // content instead of animating to that stale height.
    if (composerAnimationTimer.current !== null) {
      window.clearTimeout(composerAnimationTimer.current);
      composerAnimationTimer.current = null;
    }
    setIsComposerAnimating(false);
    setComposerHeight(null);
    setIsComposerMinimized(false);
    window.requestAnimationFrame(() => composerTextarea.current?.focus());
  }

  /** Lock the measured Composer height, animate to the target, then release it. */
  function startComposerAnimation() {
    setIsComposerAnimating(true);
    if (composerAnimationTimer.current !== null) window.clearTimeout(composerAnimationTimer.current);
    composerAnimationTimer.current = window.setTimeout(() => {
      setIsComposerAnimating(false);
      setComposerHeight(null);
      composerAnimationTimer.current = null;
    }, 340);
  }

  /** Animate color changes across the whole workspace without leaving transitions behind. */
  function toggleTheme() {
    setIsDark((current) => !current);
    setIsThemeTransitioning(true);
    if (themeTransitionTimer.current !== null) window.clearTimeout(themeTransitionTimer.current);
    themeTransitionTimer.current = window.setTimeout(() => {
      setIsThemeTransitioning(false);
      themeTransitionTimer.current = null;
    }, 340);
  }

  /** Reveal the preserved draft and focus it after the measured height starts growing. */
  function expandComposer() {
    const composer = composerRef.current;
    if (!composer) {
      setIsComposerMinimized(false);
      return;
    }
    setComposerHeight(composer.getBoundingClientRect().height);
    setIsComposerMinimized(false);
    startComposerAnimation();
    const targetHeight = expandedComposerHeight.current;
    window.requestAnimationFrame(() => {
      setComposerHeight(Math.ceil(targetHeight ?? composer.scrollHeight));
      composerTextarea.current?.focus();
    });
  }

  /** Collapse to the restore row while keeping the measured height transition intact. */
  function minimizeComposer() {
    const composer = composerRef.current;
    if (!composer) {
      setIsComposerMinimized(true);
      return;
    }
    const expandedHeight = composer.getBoundingClientRect().height;
    expandedComposerHeight.current = expandedHeight;
    setComposerHeight(expandedHeight);
    setIsComposerMinimized(true);
    startComposerAnimation();
    window.requestAnimationFrame(() => {
      const row = composer.querySelector<HTMLElement>(".composer-minimized-row");
      const style = window.getComputedStyle(composer);
      const verticalPadding =
        Number.parseFloat(style.paddingTop) + Number.parseFloat(style.paddingBottom);
      setComposerHeight(Math.ceil((row?.getBoundingClientRect().height ?? 40) + verticalPadding));
      composerWrap.current?.querySelector<HTMLButtonElement>(".composer-restore")?.focus();
    });
  }

  /** Scope Enter submission to the input itself, leaving IME and Shift+Enter untouched. */
  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (!shouldSendComposerKey({ ...event, isComposing: event.nativeEvent.isComposing,
      keyCode: event.nativeEvent.keyCode, focused: document.activeElement === event.currentTarget,
      canSend: !isSending && !submissionInProgress.current && !isConversationSubmissionBlocked &&
        Boolean(draft.trim()) && isModelSelectionAllowed(providerCatalog, selectedProvider, selectedModel),
    })) return;
    event.preventDefault();
    void handleSend();
  }

  /** Open the active conversation title as an explicit bounded rename form. */
  function beginSessionRename() {
    if (!activeSession) return;
    setSessionTitleDraft(activeSession.title ?? "");
    setIsRenamingSession(true);
  }

  /** Persist an owned conversation title without changing its active lifecycle state. */
  async function saveSessionTitle() {
    if (!activeSession || isSavingSessionTitle) return;
    const title = sessionTitleDraft.trim();
    if (!title || title.length > 255) {
      setErrorMessage("会话标题必须为 1 至 255 个字符。");
      return;
    }
    setIsSavingSessionTitle(true);
    setErrorMessage(null);
    try {
      const updatedSession = await updateSessionTitle(activeSession.session_id, title);
      setRouteSession(updatedSession);
      setSessions((current) => current.map((session) =>
        session.session_id === updatedSession.session_id ? updatedSession : session,
      ));
      setIsRenamingSession(false);
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "无法更新会话标题。");
    } finally {
      setIsSavingSessionTitle(false);
    }
  }

  /** Confirm cancellation only after the server accepts it; active Provider calls remain auditable. */
  async function handleCancelAgentWorkflow() {
    if (!run || isCancellingWorkflow) return;
    const workflowRunId = run.run_id;
    const viewId = sessionRestoreRequestId.current;
    const isCurrent = () => sessionRestoreRequestId.current === viewId;
    setIsCancellingWorkflow(true);
    setErrorMessage(null);
    try {
      const currentWorkflow = agentWorkflow ?? await getRunAgentWorkflow(workflowRunId);
      if (!isCurrent()) return;
      setAgentWorkflow((current) =>
        current?.run_id && current.run_id !== workflowRunId ? current : currentWorkflow,
      );
      if (!isAgentWorkflowCancellable(currentWorkflow.status)) return;

      const cancelledWorkflow = await cancelAgentWorkflow(
        currentWorkflow.workflow_execution_id,
      );
      if (!isCurrent()) return;
      setAgentWorkflow((current) =>
        current?.run_id && current.run_id !== workflowRunId ? current : cancelledWorkflow,
      );
      setMessages((current) =>
        current.map((message) =>
          message.run_id === workflowRunId && message.agentWorkflow && message.pending
            ? {
                ...message,
                content: message.content || "工作流已取消，未生成最终回答。",
                content_preview: message.content_preview || "工作流已取消，未生成最终回答。",
                pending: false,
                cancelled: true,
                cancellationConfirmed: true,
              }
          : message,
        ),
      );
      const refreshedRun = await getRun(workflowRunId);
      if (!isCurrent()) return;
      setRun((current) =>
        current?.run_id === workflowRunId ? refreshedRun : current,
      );
    } catch (error) {
      if (isCurrent()) setErrorMessage(error instanceof Error ? error.message : "无法取消 Agent Workflow。");
    } finally {
      if (isCurrent()) setIsCancellingWorkflow(false);
    }
  }

  /** Retire the draft only on confirmed cancellation and invalidate already pending observer reads. */
  function confirmQuickStop(runId: string) {
    workflowRecoveryController.current?.abort();
    workflowRestoreRequestId.current += 1;
    const text = "本次执行已停止，未生成最终回答。";
    setMessages(current => current.map(message =>
      message.run_id === runId && message.role === "assistant" && message.pending
        ? {...message, content: text, content_preview: text, pending: false, saving: false,
            cancelled: true, cancellationConfirmed: true, failed: false, progress: undefined}
        : message));
  }

  /** Explicitly cancel a quick Run before disconnecting; passive disconnection never cancels it. */
  async function handleStop() {
    if (isCancellingWorkflow) return;
    const viewId = sessionRestoreRequestId.current;
    const localExecution = activeSessionId ? localExecutions.current.get(activeSessionId) : null;
    const quickRunId = localExecution?.mode === "response" ? localExecution.runId
      : canStopRestoredQuickRun ? run?.run_id : undefined;
    if (quickRunId) {
      setIsCancellingWorkflow(true);
      try {
        const cancelled = await cancelPreparedRun(quickRunId);
        localExecution?.current?.abort();
        if (sessionRestoreRequestId.current !== viewId) return;
        // The cancellation response has no child records. Retain any loaded attempt totals.
        setRun(current => current?.run_id === cancelled.run_id ? { ...current, ...cancelled } : current);
        if (cancelled.status === "cancelled") confirmQuickStop(quickRunId);
        if (cancelled.status === "cancelled" && workspacePrincipal) {
          for (const saved of readPendingSubmissions(window.localStorage, workspacePrincipal.user_id)) {
            if (saved.mode === "quick" && saved.sessionId === activeSessionId) {
              finishPendingSubmission(window.localStorage, saved.owner, saved.id);
            }
          }
        }
      } catch (error) {
        if (sessionRestoreRequestId.current === viewId) {
          setErrorMessage(error instanceof Error ? error.message : "停止请求失败，请重试。");
        }
      } finally {
        if (sessionRestoreRequestId.current === viewId) setIsCancellingWorkflow(false);
      }
      return;
    }
    if (localExecution && (localExecution.preparing || localExecution.mode === "response")) {
      localExecution.current?.abort();
      return;
    }
    if (uploadProgress) {
      activeRequestController.current?.abort();
      return;
    }
    if ((canStopRestoredAgent || executionMode === "agent") && run) {
      void handleCancelAgentWorkflow();
      return;
    }
    activeRequestController.current?.abort();
  }

  /** Follow streaming output only while the reader remains at the message-list bottom. */
  function trackConversationBottom() {
    const scrollContainer = conversationScroll.current;
    if (!scrollContainer) return;
    const remainingScrollPx =
      scrollContainer.scrollHeight - scrollContainer.scrollTop - scrollContainer.clientHeight;
    shouldAutoFollowConversation.current = remainingScrollPx <= 48;
  }

  /**
   * Submit one atomic Run/Message turn, then stream its anchored quick or Agent response.
   * Replace optimistic messages with saved records before deciding whether the turn is finished.
   * Keep the previous execution facts until uploads and new-turn persistence succeed.
   * Preserve the same optional effort in both modes and replays. A session can be restored
   * from a confirmed failed turn even if the server never saved an Assistant message.
   */
  async function submitCurrentDraft() {
    const input = draft.trim();
    const selectedDisclosures = memoryDisclosures.current.sessionId === activeSessionId
      ? [...memoryDisclosures.current.items] : [];
    if (
      !input ||
      isSending ||
      isPersistedConversationExecutionActive ||
      !isModelSelectionAllowed(providerCatalog, selectedProvider, selectedModel)
    ) return;
    if (pendingProjectFiles.length + pendingUploadFiles.length > 10) {
      setErrorMessage("每条消息最多附加 10 个文件。"); return;
    }
    try { validateUploadFiles(pendingUploadFiles); }
    catch (error) { setErrorMessage(error instanceof Error ? error.message : "文件不符合要求。"); return; }
    sessionRestoreRequestId.current += 1;
    const submittedMode = executionMode;
    const submissionRestoreRequestId = sessionRestoreRequestId.current;
    const isCurrent = () => sessionRestoreRequestId.current === submissionRestoreRequestId;
    const view = {
      setErrorMessage: guardViewUpdate(isCurrent, setErrorMessage),
      setIsSending: guardViewUpdate(isCurrent, setIsSending),
      setUploadProgress: guardViewUpdate(isCurrent, setUploadProgress),
      setMessages: guardViewUpdate(isCurrent, setMessages),
      setActiveSessionId: guardViewUpdate(isCurrent, setActiveSessionId),
      setResponseCompleted: guardViewUpdate(isCurrent, setResponseCompleted),
      setAssistantSaved: guardViewUpdate(isCurrent, setAssistantSaved),
      setAssistantSaveFailed: guardViewUpdate(isCurrent, setAssistantSaveFailed),
      setPendingUploadFiles: guardViewUpdate(isCurrent, setPendingUploadFiles),
      setPendingProjectFiles: guardViewUpdate(isCurrent, setPendingProjectFiles),
      setRun: guardViewUpdate(isCurrent, setRun),
      setRunModelFacts: guardViewUpdate(isCurrent, setRunModelFacts),
      setAttemptId: guardViewUpdate(isCurrent, setAttemptId),
      setObservedQuickCalls: guardViewUpdate(isCurrent, setObservedQuickCalls),
      setRunUsage: guardViewUpdate(isCurrent, setRunUsage),
      resetAgentWorkflowFacts: guardViewUpdate(isCurrent, resetAgentWorkflowFacts),
      clearCommittedDraft: guardViewUpdate(isCurrent, clearCommittedDraft),
    };
    const savedDraftKey = draftStorageKey.current;
    const executionRequest = {
      current: null as AbortController | null, mode: submittedMode, preparing: true,
      runId: undefined as string | undefined,
    };
    if (activeSessionId) localExecutions.current.set(activeSessionId, executionRequest);
    const latestAssistantText = { current: "" };
    const latestReasoningBlocks = { current: [] as ReasoningPresentation[] };
    const activeResponseAttemptId = { current: null as string | null };
    const lastResponseSequence = { current: 0 };
    const assistantProjectionFrame = { current: null as number | null };
    const uploadCache = new Map(uploadedFileCache.current);
    /** Project only this request's private buffers into its still-visible message. */
    function scheduleAssistantProjection(assistantLocalId: string) {
      if (!isCurrent() || assistantProjectionFrame.current !== null) return;
      assistantProjectionFrame.current = window.requestAnimationFrame(() => {
        assistantProjectionFrame.current = null;
        view.setMessages(current => current.map(message => message.local_id === assistantLocalId
          ? { ...message, content: latestAssistantText.current, content_preview: latestAssistantText.current, reasoningBlocks: latestReasoningBlocks.current } : message));
      });
    }
    let submittedRunId: string | null = null;
    let submittedAssistantLocalId: string | null = null;
    let submittedSessionId: string | null = null;
    let pendingSubmission: PendingSubmission | null = null;
    let hasSavedQuickMessage = false;
    let observeQuickAfterDisconnect = false;
    let syncNotificationSessionId = activeSessionId;

    /** Preserve the current view and sidebar; never navigate after a switch or a new draft. */
    function keepSubmittedConversation(restorable: boolean) {
      if (!submittedSessionId || !isCurrent() || window.location.pathname !== pathname) return;
      const path = terminalConversationNavigationTarget(workspaceRoute, submittedSessionId, restorable);
      if (!path) return;
      restoredRouteKey.current = workspaceRouteKey({kind: "conversation", sessionId: submittedSessionId});
      window.history.replaceState(null, "", path);
    }

    /** Keep the address before clearing the exact submission, including failures with no answer. */
    function confirmSubmission(snapshot: SubmissionSnapshot) {
      if (!submittedRunId || !isPersistedSubmissionTerminal(
        {run_id: submittedRunId, session_id: submittedSessionId}, snapshot,
      )) return;
      keepSubmittedConversation(true);
      if (pendingSubmission) {
        finishPendingSubmission(window.localStorage, pendingSubmission.owner, pendingSubmission.id);
        pendingSubmission = null;
      }
    }

    if (syncNotificationSessionId) {
      publishConversationSyncEvent("submission-started", syncNotificationSessionId);
    }

    view.setIsSending(true);
    view.setErrorMessage(null);
    const userMessage = createLocalMessage("user", input);

    try {
      if (!isActiveSessionReadyForSubmission(activeSessionId, activeSession)) {
        throw new Error("当前会话尚未读取完成，请稍后重试。");
      }
      const uploadController = new AbortController();
      executionRequest.current = uploadController;
      if (isCurrent()) activeRequestController.current = uploadController;
      const fileIds: string[] = [];
      for (const file of pendingProjectFiles) {
        if (!activeSession?.project_id) throw new Error("请选择项目会话。");
        view.setUploadProgress(`正在准备：${file.filename}`);
        const key = `project:${file.requestKey}`;
        let uploaded = uploadCache.get(key);
        if (!uploaded) {
          uploaded = await nexusFetch<UserFile>(`projects/${activeSession.project_id}/files/${file.project_file_id}/attachments`, {
            method: "POST", signal: uploadController.signal,
            body: JSON.stringify({ session_id: activeSession.session_id, idempotency_key: file.requestKey }),
          });
          uploadCache.set(key, uploaded);
          if (isCurrent()) uploadedFileCache.current.set(key, uploaded);
        }
        fileIds.push(uploaded.file_id);
      }
      for (const file of pendingUploadFiles) {
        view.setUploadProgress(`正在上传并解析：${file.name}`);
        const key = pendingUploadFileKey(file);
        let uploaded = uploadCache.get(key);
        if (!uploaded) {
          uploaded = await uploadUserFile(file, crypto.randomUUID(), uploadController.signal);
          uploadCache.set(key, uploaded);
          if (isCurrent()) uploadedFileCache.current.set(key, uploaded);
        }
        fileIds.push(uploaded.file_id);
      }
      if (uploadController.signal.aborted) return;
      view.setUploadProgress("");
      if (workspacePrincipal) {
        const previous = (await reconcileSavedSubmissions(
          readPendingSubmissions(window.localStorage, workspacePrincipal.user_id)
            .filter((item) => item.sessionId === (activeSession?.session_id ?? null)),
        ))[0];
        if (previous) {
          void recoverPendingSubmission(previous);
          throw new Error("正在确认原提交，请勿重复发送。");
        }
        const identity = {
          id: crypto.randomUUID(), owner: workspacePrincipal.user_id,
          sessionId: activeSession?.session_id ?? null,
          sessionKey: crypto.randomUUID(), turnKey: crypto.randomUUID(), input, fileIds,
          memoryDisclosures: selectedDisclosures,
        };
        pendingSubmission = submittedMode === "agent" ? {
          ...identity, version: 2, mode: "agent",
          workflow: createGeneralAgentWorkflowRequest({
            binding: { ...target,
              structured_output_mode: followDefault ? "prompted_json" : agentStructuredOutputMode(selectedProvider as ProviderName),
              timeout_seconds: 60 },
            reviewPolicy, maxParallelAgents, idempotencyKey: crypto.randomUUID(),
            reasoning: submittedReasoning,
          }),
        } : {...identity, version: 2, mode: "quick", responseKey: crypto.randomUUID(),
          response: {...target,
            timeout_seconds: null,
            reasoning: submittedReasoning,
            reasoning_display_policy: reasoningDisplayPolicy}};
        savePendingSubmission(window.localStorage, pendingSubmission);
      }
      view.setMessages((current) => [...current, userMessage]);
      let session = activeSession;
      if (!session && activeSessionId) {
        throw new Error("当前会话尚未读取完成，请稍后重试。");
      }
      if (!session) {
        session = await createSession(input.slice(0, 42), pendingSubmission?.sessionKey);
        setSessions((current) => [session as Session, ...current]);
        view.setActiveSessionId(session.session_id);
        syncNotificationSessionId = session.session_id;
        publishConversationSyncEvent("submission-started", session.session_id);
      }
      submittedSessionId = session.session_id;
      if (pendingSubmission) {
        pendingSubmission = { ...pendingSubmission, sessionId: session.session_id };
        savePendingSubmission(window.localStorage, pendingSubmission);
      }
      localExecutions.current.set(submittedSessionId, executionRequest);

      const createdTurn = await createConversationTurn(session.session_id, {
        content_text: input,
        ...(pendingSubmission ? { idempotency_key: pendingSubmission.turnKey } : {}),
        ...(fileIds.length ? { file_ids: fileIds } : {}),
      });
      // Upload failure must preserve the previous saved response and its no-workflow proof.
      // Replace execution facts only after the server has created the new conversation turn.
      view.setResponseCompleted(false);
      view.setAssistantSaved(false);
      view.setAssistantSaveFailed(false);
      view.resetAgentWorkflowFacts();
      latestAssistantText.current = "";
      latestReasoningBlocks.current = [];
      activeResponseAttemptId.current = null;
      lastResponseSequence.current = 0;
      if (assistantProjectionFrame.current !== null) {
        window.cancelAnimationFrame(assistantProjectionFrame.current);
        assistantProjectionFrame.current = null;
      }
      view.setPendingUploadFiles([]);
      view.setPendingProjectFiles([]);
      if (isCurrent()) uploadedFileCache.current.clear();
      if (isCurrent()) view.clearCommittedDraft();
      else clearConversationDraft(window.sessionStorage, savedDraftKey);
      const createdRun = createdTurn.run;
      view.setMessages((current) => current.map((message) =>
        message.local_id === userMessage.local_id
          ? { ...messageFromMessage(createdTurn.message), local_id: userMessage.local_id }
          : message,
      ));
      submittedRunId = createdRun.run_id;
      // A durable turn has a stable address even before the first provider fragment.
      keepSubmittedConversation(true);
      executionRequest.runId = createdRun.run_id;
      view.setRun(createdRun);
      if (uploadController.signal.aborted) {
        await cancelPreparedRun(createdRun.run_id);
        throw new DOMException("Preparation cancelled", "AbortError");
      }
      view.setRunModelFacts(followDefault
        ? { provider: "Nexus", model: "平台默认" }
        : { provider: selectedProvider, model: selectedModel });
      try {
        await grantSelectedMemories(createdRun.run_id, selectedDisclosures, uploadController.signal);
      } catch (error) {
        // No model has started; end this prepared Run instead of leaving the conversation locked.
        await cancelPreparedRun(createdRun.run_id);
        throw error;
      }
      if (isCurrent()) {
        memoryDisclosures.current = {sessionId: null, items: []};
        setDisclosureRevision(value => value + 1);
      }

      const assistantMessage = createLocalMessage("assistant", "", createdRun.run_id);
      submittedAssistantLocalId = assistantMessage.local_id;
      assistantMessage.pending = true;
      assistantMessage.agentWorkflow = submittedMode === "agent";
      view.setMessages((current) => [...current, assistantMessage]);

      if (submittedMode === "agent") {
        executionRequest.preparing = false;
        const workflowResult = await executeAgentWorkflow(createdRun, assistantMessage, isCurrent,
          executionRequest, pendingSubmission?.mode === "quick" ? undefined : pendingSubmission?.workflow);
        confirmSubmission(workflowResult);
        return;
      }

      const responseController = new AbortController();
      let visibleRound: string | null = null;
      const observedAttempts = new Set<string>();
      executionRequest.preparing = false;
      executionRequest.current = responseController;
      if (isCurrent()) activeRequestController.current = responseController;
      const response = await fetch("/api/nexus/responses", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream", ...browserCsrfHeaders() },
        signal: responseController.signal,
        body: JSON.stringify(pendingSubmission?.mode === "quick"
          ? quickResponseRequest(pendingSubmission, createdRun.run_id, createdTurn.message.message_id) : {
          run_id: createdRun.run_id,
          current_user_message_id: createdTurn.message.message_id,
          ...target,
          input,
          timeout_seconds: null,
          reasoning: submittedReasoning,
          reasoning_display_policy: reasoningDisplayPolicy,
          idempotency_key: crypto.randomUUID(),
          stream: true,
        }),
      });

      if (!response.ok) {
        const body = (await response.json().catch(() => null)) as { detail?: string } | null;
        throw new Error(body?.detail ?? `模型请求失败（${response.status}）`);
      }

      /** Apply one live or replayed response event exactly once in sequence order. */
      const applyResponseEvent = async (event: Parameters<typeof applyReasoningStreamEvent>[1]) => {
        const data = event.data;
        const eventAttemptId = data.attempt_id ?? event.response_id;
        // The stream keeps one root id for cancellation; each tool round has its own source.
        const source = typeof data.source_attempt_id === "string" ? data.source_attempt_id : eventAttemptId;
        if (source && !observedAttempts.has(source)) {
          observedAttempts.add(source);
          view.setObservedQuickCalls({ runId: createdRun.run_id, count: observedAttempts.size });
        }
        if (eventAttemptId) {
          activeResponseAttemptId.current = eventAttemptId;
          view.setAttemptId(eventAttemptId);
        }
        const nextReasoningBlocks = applyReasoningStreamEvent(
          latestReasoningBlocks.current,
          event,
        );
        if (nextReasoningBlocks !== latestReasoningBlocks.current) {
          latestReasoningBlocks.current = nextReasoningBlocks;
          scheduleAssistantProjection(assistantMessage.local_id);
        }
        if (event.type === "response.tool.progress" && typeof data.tool_call_count === "number") {
          latestAssistantText.current = "";
          const progress = `已调用 ${data.tool_call_count} 次工具 · 生成中`;
          view.setMessages(current => current.map(item =>
            item.local_id === assistantMessage.local_id && item.pending
              ? {...item, content: "", content_preview: "", progress} : item));
        }
        if (event.type === "response.text.delta" && data.delta) {
          if (source && source !== visibleRound) {
            visibleRound = source;
            latestAssistantText.current = "";
          }
          latestAssistantText.current += data.delta;
          scheduleAssistantProjection(assistantMessage.local_id);
        }
        if (event.type === "response.usage" && data.usage) {
          view.setRunUsage({
            input: data.usage.input_tokens ?? null,
            output: data.usage.output_tokens ?? null,
            cost: data.usage.estimated_cost ?? "—",
          });
        }
        if (event.type === "response.completed") {
          view.setResponseCompleted(true);
          const responseResult = data.response;
          const completedText = responseResult?.output_text ?? latestAssistantText.current;
          const isTruncated = isResponseOutputTruncated(responseResult?.finish_reason);
          latestAssistantText.current = completedText;
          latestReasoningBlocks.current = responseResult?.reasoning_blocks ?? latestReasoningBlocks.current;
          if (assistantProjectionFrame.current !== null) {
            window.cancelAnimationFrame(assistantProjectionFrame.current);
            assistantProjectionFrame.current = null;
          }
          view.setAttemptId(responseResult?.id ?? data.attempt_id ?? null);
          view.setMessages((current) =>
            current.map((message) =>
              message.local_id === assistantMessage.local_id
                ? {
                    ...message,
                    content: completedText,
                    content_preview: completedText,
                    reasoningBlocks: latestReasoningBlocks.current,
                    pending: false,
                    saving: true,
                    truncated: isTruncated,
                  }
                : message,
            ),
          );
          view.setRunUsage({
            input: responseResult?.usage.input_tokens ?? null,
            output: responseResult?.usage.output_tokens ?? null,
            cost: responseResult?.usage.estimated_cost ?? "—",
          });
          try {
            if (!completedText) throw new Error("响应没有可保存的文本。");
            if (data.assistant_message_id) {
              const savedMessageId = data.assistant_message_id;
              hasSavedQuickMessage = true;
              view.setAssistantSaved(true);
              view.setMessages(current => current.map(message => message.local_id === assistantMessage.local_id
                ? {...message, message_id: savedMessageId, saving: false} : message));
            } else {
            const savedMessage = await createMessage(session.session_id, {
              role: "assistant",
              content_text: completedText,
              run_id: createdRun.run_id,
              source_model_attempt_id: responseResult?.id,
              metadata_json: responseMessageMetadata(responseResult?.finish_reason),
            });
            hasSavedQuickMessage = true;
            view.setAssistantSaved(true);
            view.setMessages((current) =>
              current.map((message) =>
                message.local_id === assistantMessage.local_id
                  ? { ...message, ...messageFromMessage(savedMessage), local_id: message.local_id, saving: false }
                  : message,
              ),
            );
            }
          } catch (error) {
            view.setAssistantSaveFailed(true);
            view.setErrorMessage(
              `响应已生成，但会话保存失败：${error instanceof Error ? error.message : "请稍后重试。"}`,
            );
            view.setMessages((current) =>
              current.map((message) =>
                message.local_id === assistantMessage.local_id
                  ? { ...message, saving: false, saveFailed: true }
                  : message,
              ),
            );
          }
          view.setRun(await getRun(createdRun.run_id));
          if (isCurrent()) await restoreAgentWorkflowForRun(createdRun.run_id);
        }
        if (event.type === "response.failed") {
          const message = data.error?.message ?? "模型生成失败，已保留已收到的部分文本。";
          view.setErrorMessage(message);
          view.setResponseCompleted(false);
          view.setAssistantSaved(false);
          view.setAssistantSaveFailed(false);
          view.setMessages((current) =>
            current.map((item) =>
              item.local_id === assistantMessage.local_id
                ? { ...item, pending: false, saving: false, failed: true }
                : item,
            ),
          );
        }
        lastResponseSequence.current = event.sequence;
      };

      try {
        await readStreamEvents(response, applyResponseEvent);
      } catch (streamError) {
        if (pendingSubmission?.mode === "quick" && !responseController.signal.aborted) {
          // A whole-turn cursor cannot be used in the first Attempt's event namespace.
          observeQuickAfterDisconnect = true;
          return;
        }
        const responseAttemptId = activeResponseAttemptId.current;
        if (responseController.signal.aborted || !responseAttemptId) throw streamError;
        await replayCommittedStreamEvents(
          (afterSequence) => replayModelResponseEvents(responseAttemptId, afterSequence),
          applyResponseEvent,
          { afterSequence: lastResponseSequence.current },
        );
      }
      if (pendingSubmission) {
        confirmSubmission(await getRun(createdRun.run_id));
      }
    } catch (error) {
      if (executionRequest.current?.signal.aborted) {
        view.setErrorMessage("已请求停止，运行详情仍以服务端最终状态为准。");
      } else {
        view.setErrorMessage(error instanceof Error ? error.message : "发送失败，请稍后重试。");
      }
      view.setMessages((current) =>
        current.map((item) =>
          item.pending
            ? {
                ...item,
                pending: false,
                failed: !(executionRequest.current?.signal.aborted),
                cancelled: Boolean(executionRequest.current?.signal.aborted),
              }
            : item.saving
              ? { ...item, saving: false, saveFailed: true, failed: true }
            : item,
        ),
      );
      if (isCurrent() && submittedMode === "agent" && submittedRunId) {
        await restoreAgentWorkflowForRun(
          submittedRunId,
          submittedAssistantLocalId ?? undefined,
          confirmSubmission,
        );
      }
    } finally {
      if (!observeQuickAfterDisconnect && submittedMode !== "agent" && submittedRunId &&
          sessionRestoreRequestId.current === submissionRestoreRequestId) {
        // A failed/aborted SSE stream is not proof that server cleanup has finished.
        // Follow the whole Run until cleanup commits, without starting another request.
        workflowRecoveryController.current?.abort();
        const recovery = new AbortController();
        workflowRecoveryController.current = recovery;
        const runId = submittedRunId;
        void followWorkflowResult({
          signal: recovery.signal,
          read: (signal) => getRun(runId, signal),
          apply: (updatedRun) => {
            confirmSubmission(updatedRun);
            view.setRun((current) => current?.run_id === runId ? updatedRun : current);
            if (updatedRun.status === "cancelled") {
              view.setMessages((current) => current.map((message) =>
                message.run_id === runId && message.cancelled
                  ? { ...message, cancellationConfirmed: true } : message,
              ));
            }
          },
          onError: () => {
            view.setErrorMessage("暂时无法确认执行是否结束，正在重试读取状态；请勿重复提交。");
          },
        });
      }
      view.setUploadProgress("");
      if (isCurrent()) activeRequestController.current = null;
      if (assistantProjectionFrame.current !== null) window.cancelAnimationFrame(assistantProjectionFrame.current);
      view.setIsSending(false);
      const ownedSessionId = submittedSessionId ?? syncNotificationSessionId;
      const ownsExecution = Boolean(ownedSessionId &&
        localExecutions.current.get(ownedSessionId) === executionRequest);
      if (ownsExecution && ownedSessionId) localExecutions.current.delete(ownedSessionId);
      if (syncNotificationSessionId) {
        publishConversationSyncEvent("submission-finished", syncNotificationSessionId);
      }
      if (observeQuickAfterDisconnect && isCurrent() && submittedSessionId) {
        await restoreSession(submittedSessionId, undefined, confirmSubmission);
      } else if (ownsExecution && !isCurrent() && submittedSessionId === activeSessionIdValue.current) {
        void restoreSessionHandler.current(submittedSessionId!);
      }
      // A saved quick reply still has a stable address if the following Run read failed.
      keepSubmittedConversation(hasSavedQuickMessage);
    }
  }

  /** Serialize same-session submissions across tabs before entering the billable request flow. */
  async function handleSend() {
    if (submissionInProgress.current) return;
    if (isConversationSubmissionBlocked) {
      setErrorMessage(
        isActiveSessionBusyInAnotherTab
          ? "此会话正在另一个标签页生成回复，请等待完成后再发送。"
          : "此会话仍有服务端运行正在处理，请等待运行结束后再发送。",
      );
      return;
    }
    submissionInProgress.current = true;
    const viewId = sessionRestoreRequestId.current + 1;
    try {
      const lockManager = "locks" in navigator ? navigator.locks : null;
      const result = await runWithConversationSubmissionLock(
        lockManager,
        activeSessionId,
        submitCurrentDraft,
      );
      if (!result.acquired) {
        setErrorMessage("此会话正在另一个标签页生成回复，请等待完成后再发送。");
      }
    } finally {
      if ([viewId - 1, viewId].includes(sessionRestoreRequestId.current)) submissionInProgress.current = false;
    }
  }

  /** Use the same authoritative state in the inspector after a reload as during live submission. */
  function quickStatusLabel() {
    if (run && ["failed", "cancel_requested", "cancelled"].includes(run.status)) return runStatusLabel(run.status);
    if (assistantSaveFailed) return "保存失败";
    if (assistantSaved) return lastAssistantMessage?.truncated ? "已截断并保存" : "已保存";
    if (responseCompleted) return "已生成，待保存";
    if (lastAssistantMessage?.pending && lastAssistantMessage.progress) return lastAssistantMessage.progress;
    return isSending ? "生成中" : run ? runStatusLabel(run.status) : "等待运行";
  }
  const statusLabel = agentWorkflow ? agentWorkflowStatusLabel(agentWorkflow.status) : quickStatusLabel();

  /** Revoke the current browser session before returning to the login boundary. */
  async function handleLogout() {
    try {
      await logoutCurrentUser();
      window.location.replace("/");
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "退出失败，请重试。");
    }
  }

  /** Close personal settings while preserving the trigger element for focus restoration. */
  const closePersonalSettings = useCallback(() => {
    setIsPersonalSettingsOpen(false);
  }, []);

  if (authenticationState !== "authenticated" || !workspacePrincipal) {
    return (
      <AuthenticationGate
        isChecking={authenticationState === "checking"}
        unavailableMessage={workspaceAccessError}
        onAuthenticated={(principal) => {
          setWorkspacePrincipal(principal);
          setAuthenticationState("authenticated");
        }}
      />
    );
  }

  return (
    <main
      className={`app-shell ${isDark ? "theme-dark" : ""} ${isThemeTransitioning ? "is-theme-transitioning" : ""}`}
      style={{ "--composer-clearance": `${composerClearancePx}px` } as CSSProperties}
      {...fileDrop.handlers}
    >
      {fileDrop.active && <div className="file-drop-overlay" role="status">
        {isSending ? "当前对话正在运行，请切换到其他对话添加文件" : "松开以添加文件，发送消息时上传"}
      </div>}
      <aside className={`sidebar ${isSidebarOpen ? "is-open" : ""}`} aria-label="会话导航">
        <div className="brand-row">
          <div className="brand-mark" aria-hidden="true"><span /></div>
          <span className="brand-name">NexusPilot</span>
          <button className="icon-button sidebar-close" onClick={() => setIsSidebarOpen(false)} aria-label="关闭会话列表">×</button>
        </div>

        <button className="new-chat" onClick={handleNewConversation}>
          <span aria-hidden="true">＋</span>
          新对话
          <kbd>⌘ K</kbd>
        </button>

        <WorkspaceLinks />

        <div className="session-group">
          <div className="session-group-heading">
            <p className="eyebrow">最近会话</p>
            {sessionQuery && <span>匹配 {visibleSessions.length}</span>}
          </div>
          <label className="session-search">
            <span aria-hidden="true">⌕</span>
            <input
              type="search"
              value={sessionQuery}
              onChange={(event) => setSessionQuery(event.target.value)}
              placeholder="搜索会话标题"
              aria-label="搜索会话标题"
            />
            {sessionQuery && (
              <button type="button" onClick={() => setSessionQuery("")} aria-label="清除会话搜索">×</button>
            )}
          </label>
          <div className="session-list-scroll">
            {sessions.length === 0 ? (
              <p className="empty-sessions">发送第一条消息后，会话会出现在这里。</p>
            ) : visibleSessions.length === 0 ? (
              <p className="empty-sessions">没有匹配的会话。</p>
            ) : sessionGroups.map((group) => (
              <section className="session-date-group" key={group.key} aria-label={`${group.label}会话`}>
                <div className="session-date-heading">
                  <span>{group.label}</span>
                  <small>{group.items.length}</small>
                </div>
                <nav>
                  {group.items.map((session) => {
                    const title = session.title ?? "未命名会话";
                    return <button
                      key={session.session_id}
                      className={`session-item ${activeSessionId === session.session_id ? "active" : ""}`}
                      aria-current={activeSessionId === session.session_id ? "page" : undefined}
                      title={title}
                      onClick={() => void handleSelectSession(session.session_id)}
                    >
                      <span className="session-copy">
                        <strong>{title}</strong>
                      </span>
                      <time>{formatTime(session.updated_at)}</time>
                    </button>;
                  })}
                </nav>
              </section>
            ))}
          </div>
        </div>

        <div className="sidebar-footer">
          <button
            type="button"
            className="account-settings-trigger"
            aria-haspopup="dialog"
            aria-expanded={isPersonalSettingsOpen}
            onClick={() => setIsPersonalSettingsOpen(true)}
          >
            <span className="account-settings-avatar" aria-hidden="true">
              {Array.from(workspacePrincipal.display_name.trim())[0]?.toUpperCase() ?? "N"}
            </span>
            <span className="account-settings-copy">
              <strong>{workspacePrincipal.display_name}</strong>
              <small>个人设置</small>
            </span>
            <span className="account-settings-chevron" aria-hidden="true">⌘</span>
          </button>
          <div className="sidebar-settings-links">
            <button
              type="button"
              className="settings-link"
              onClick={() => setIsPersonalSettingsOpen(true)}
            >
              设置
            </button>
            <Link className="settings-link" href="/settings/models">模型目录</Link>
          </div>
          <div className="environment-dot"><span />开发环境</div>
          <span className={`connection-label ${connectionState}`}>
            {connectionState === "connected" ? "API 已连接" : connectionState === "checking" ? "检查中" : "API 未连接"}
          </span>
        </div>
      </aside>

      {isSidebarOpen && <button className="mobile-scrim" onClick={() => setIsSidebarOpen(false)} aria-label="关闭会话列表" />}

      <section className="workspace">
        <header className="topbar">
          <button className="icon-button mobile-menu" onClick={() => setIsSidebarOpen(true)} aria-label="打开会话列表">☰</button>
          <div className="conversation-identity">
            <span className="conversation-avatar" aria-hidden="true">{conversationInitial}</span>
            <div className="conversation-title-block">
              <div className="conversation-kicker">
                <span>{activeSession ? "会话" : "工作台"}</span>
                {activeSession?.project_id && (
                  <>
                    <span aria-hidden="true">·</span>
                    <Link
                      className="conversation-project-link"
                      href={projectWorkspacePath(activeSession.project_id)}
                      title="返回所属项目"
                    >
                      {conversationProject?.project_name ?? "所属项目"} ↗
                    </Link>
                  </>
                )}
                {activeSession && <span className="conversation-kicker-time">· {formatTime(activeSession.updated_at)}</span>}
              </div>
              {isRenamingSession && activeSession ? (
                <form
                  className="conversation-title-form"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void saveSessionTitle();
                  }}
                >
                  <input
                    value={sessionTitleDraft}
                    onChange={(event) => setSessionTitleDraft(event.target.value)}
                    maxLength={255}
                    autoFocus
                    aria-label="会话标题"
                  />
                  <button type="submit" disabled={isSavingSessionTitle}>保存</button>
                  <button type="button" onClick={() => setIsRenamingSession(false)}>取消</button>
                </form>
              ) : (
                <div className="conversation-title-row">
                  <h1 title={activeSession?.title ?? "新对话"}>{activeSession?.title ?? "新对话"}</h1>
                  {activeSession && <button type="button" className="title-rename" onClick={beginSessionRename}>重命名</button>}
                </div>
              )}
            </div>
          </div>
          <div className="topbar-actions">
            {activeSession && (
              <span className="conversation-status" data-tone={conversationStatus.tone} role="status" aria-label={`会话状态：${conversationStatus.label}`}>
                <i aria-hidden="true" />{conversationStatus.label}
              </span>
            )}
            <button className="icon-button" onClick={toggleTheme} aria-label="切换明暗主题">{isDark ? "☀" : "◐"}</button>
            <button
              className="icon-button"
              onClick={() => setIsPersonalSettingsOpen(true)}
              aria-label="打开个人设置"
              aria-haspopup="dialog"
              aria-expanded={isPersonalSettingsOpen}
            >
              ⚙
            </button>
            <button className={`detail-toggle ${isInspectorOpen ? "active" : ""}`} onClick={() => setIsInspectorOpen((current) => !current)}>
              <span className="status-dot" />运行详情
            </button>
          </div>
        </header>

        <div
          className="conversation-stage"
          style={{ "--composer-clearance": `${composerClearancePx}px` } as CSSProperties}
        >
          <div
            className="conversation-scroll"
            ref={conversationScroll}
            onScroll={trackConversationBottom}
          >
            {messages.length === 0 ? (
              <div className="empty-state">
                <div className="empty-state-mark" aria-hidden="true">N</div>
                <p className="eyebrow">可审计的模型工作台</p>
                <h2>从一个明确的问题开始</h2>
                <p>每次请求都会保留运行记录。开启记忆后，回答可参考相关的个人和项目记忆。</p>
                <div className="suggestion-row" aria-label="快速开始建议">
                  {["比较当前模型路由策略", "解释一次请求的失败边界", "规划长文本任务的模型选择"].map((suggestion) => (
                    <button key={suggestion} onClick={() => updateDraft(suggestion)}>{suggestion}</button>
                  ))}
                </div>
              </div>
            ) : (
              <>
                {hasMoreMessages && (
                  <button className="history-more" onClick={() => void handleLoadMoreMessages()} disabled={isLoadingMoreMessages}>
                    {isLoadingMoreMessages ? "正在加载消息…" : "加载更多消息"}
                  </button>
                )}
                {messages.map((message) => (
                  <article className={`message ${message.role === "user" ? "user-message" : "assistant-message"}`} key={message.local_id}>
                {message.role === "user" ? (
                  <>
                    <div className="message-meta"><span>你</span><time>{formatTime(message.created_at)}</time></div>
                    <p className="user-bubble">{message.content}</p>
                    {messageFiles(message.metadata_json).length > 0 && (
                      <div className="message-file-list">
                        {messageFiles(message.metadata_json).map((file) => (
                          <a
                            className="message-file"
                            key={file.file_id}
                            href={`/api/nexus/files/${encodeURIComponent(file.file_id)}/content`}
                            title={file.filename}
                            aria-label={`下载 ${file.filename}`}
                          >
                            <span className="message-file-kind" aria-hidden="true">{messageFileKind(file.filename)}</span>
                            <span className="message-file-name">{file.filename}</span>
                            <span className="message-file-action" aria-hidden="true">↓</span>
                          </a>
                        ))}
                      </div>
                    )}
                  </>
                ) : (
                  <>
                    <div className="assistant-heading">
                      <div className="assistant-avatar"><span /></div>
                      <div>
                        <strong>NexusPilot</strong>
                        <small><i className={message.failed || message.cancelled || message.saveFailed || message.truncated ? "failed-dot" : ""} /> {message.cancelled ? cancelledMessageStatusLabel(message.cancellationConfirmed) : message.saveFailed ? "已生成 · 保存失败" : message.failed ? (message.agentWorkflow ? "工作流失败" : "生成失败") : message.pending ? (message.agentWorkflow ? "Agent Workflow 运行中" : message.progress ?? "生成中") : message.saving ? "已生成 · 正在保存" : message.truncated ? "达到输出上限 · 已保存部分回复" : message.agentWorkflow ? "工作流已完成" : "已完成"}</small>
                      </div>
                    </div>
                    <div className="assistant-content">
                      {message.reasoningBlocks.map((presentation) => (
                        <ReasoningView
                          key={presentation.block_id}
                          presentation={presentation}
                        />
                      ))}
                      {message.agentWorkflow && message.run_id === run?.run_id && (
                        <AgentWorkflowActivityFeed events={agentEventState.events} cancelled={message.cancelled} />
                      )}
                      {message.agentWorkflow && message.pending && message.run_id === run?.run_id &&
                        agentEventState.draft?.text ? (
                        <div aria-label="回答草稿">
                          <p className="stream-note">回答草稿 · 尚未定稿</p>
                          <MarkdownContent content={agentEventState.draft.text} />
                        </div>
                      ) : message.agentWorkflow && message.pending ? (
                        <div className="agent-answer-pending" role="status">
                          <span className="typing-line" aria-hidden="true"><span /><span /><span /></span>
                          <span>{agentWorkflow?.status === "waiting_for_input" ? "等待你的回复" : "正在处理任务…"}</span>
                        </div>
                      ) : message.content ? (
                        <MarkdownContent
                          content={message.content}
                          citationTargets={message.agentWorkflow && message.run_id === run?.run_id
                            ? citationTargetsForContent(message.content, currentClaimEntries)
                            : []}
                          onCitationClick={handleOpenCitation}
                        />
                      ) : (
                        <p className="typing-line"><span /> <span /> <span /></p>
                      )}
                      {message.run_id && !message.pending && !message.saving && (
                        <MemoryReceipts key={`memory:${message.run_id}`} runId={message.run_id}
                          projectId={activeSession?.project_id ?? undefined} />
                      )}
                      {message.run_id && !message.pending && !message.saving && (
                        <RunArtifacts key={message.run_id} runId={message.run_id} />
                      )}
                      {message.saving && <p className="stream-note">模型响应已完成，正在写入会话记录。</p>}
                      {message.truncated && !message.pending && <p className="stream-note error-note">模型达到输出 Token 上限，以上是已保存的部分回复；可以要求模型继续，或重新生成更短的回答。</p>}
                      {message.saveFailed && <p className="stream-note error-note">响应已生成，但会话保存失败；已保留当前文本。</p>}
                      {(message.failed || message.cancelled) && <p className="stream-note error-note">此状态不代表已生成最终答案；可查看运行详情或再次提问。</p>}
                    </div>
                    {!message.pending && !message.saving && (
                      <div className="message-actions">
                        <button onClick={() => void handleCopy(message)}>{copiedMessageId === message.local_id ? "已复制" : "复制"}</button>
                        <button onClick={() => handleRepeatQuestion(message)}>再次提问</button>
                        {message.agentWorkflow && <button onClick={() => void handleOpenRunEvidence(message, "sources")}>
                          查看结论与来源{message.run_id === run?.run_id && currentClaimEntries.length > 0 ? ` · ${currentClaimEntries.length} 条` : ""}
                        </button>}
                        <button onClick={() => void handleOpenRunEvidence(message)}>查看运行证据 ↗</button>
                      </div>
                    )}
                  </>
                )}
                  </article>
                ))}
              </>
            )}
          </div>

          <div className="composer-wrap" ref={composerWrap}>
            <div ref={composerRef} className={`composer ${isComposerMinimized ? "is-minimized" : ""} ${isComposerAnimating ? "is-composer-animating" : ""}`} style={composerHeight === null ? undefined : { height: composerHeight }}>
              <div className="composer-shell">
              <div className="composer-minimized-row" aria-hidden={!isComposerMinimized} inert={!isComposerMinimized}>
                <button type="button" className="composer-restore" aria-expanded={!isComposerMinimized} aria-controls="composer-editor" onClick={expandComposer}>
                  展开输入框{draft.trim() ? " · 有草稿" : ""}{pendingUploadFiles.length ? ` · ${pendingUploadFiles.length} 个文件` : ""}
                </button>
                {showStopAction && <button type="button" className="composer-quiet-button" disabled={isCancellingWorkflow} onClick={handleStop}>{executionMode === "agent" && !canStopRestoredQuickRun ? "取消工作流" : "停止生成"}</button>}
              </div>
              <div id="composer-editor" className="composer-editor" aria-hidden={isComposerMinimized} inert={isComposerMinimized}>
              <span id="composer-keyboard-hint" className="composer-keyboard-hint">Enter 发送 · Shift+Enter 换行</span>
              <button type="button" className="composer-minimize" aria-label="收起输入框" aria-expanded={!isComposerMinimized} aria-controls="composer-editor" onClick={minimizeComposer}>收起</button>
              <textarea
                ref={composerTextarea}
                value={draft}
                onChange={(event) => updateDraft(event.target.value)}
                onKeyDown={handleComposerKeyDown}
                aria-describedby="composer-keyboard-hint"
                placeholder="输入问题，或粘贴内容…"
                aria-label="消息内容"
                rows={1}
              />
              {run && <UserInteractions key={run.run_id} runId={run.run_id}
                active={["pending", "running"].includes(run.status)} />}
              <MemoryDisclosurePicker key={`${activeSessionId ?? "new"}:${disclosureRevision}`}
                projectId={activeSession?.project_id ?? undefined} disabled={isSending || isPersistedConversationExecutionActive}
                onChange={items => { memoryDisclosures.current = {sessionId: activeSessionId, items}; }} />
              {isActiveSessionBusyInAnotherTab && (
                <p className="composer-sync-note" role="status">
                  此会话正在另一个标签页生成；完成后会自动读取最新消息。
                </p>
              )}
              {!isActiveSessionBusyInAnotherTab && isPersistedConversationExecutionActive && !isSending && (
                <p className="composer-sync-note" role="status">
                  {agentWorkflow?.status === "waiting_for_input" || lastAssistantMessage?.progress === "等待你的回复"
                    ? "请先回复当前任务的问题，或停止执行。"
                    : showStopAction ? "正在接收后台进度。切换对话不会停止执行。"
                    : "正在确认此会话的执行状态，请勿重复提交。"}
                </p>
              )}
              <PendingUploadFiles
                files={pendingUploadFiles}
                disabled={isSending}
                onRemove={handlePendingFileRemove}
              />
              {pendingProjectFiles.length > 0 && <ul aria-label="待附加项目文件" className="project-attachment-chips">
                {pendingProjectFiles.map(file => <li key={file.project_file_id}>
                  <span>{file.filename}</span><button type="button" disabled={isSending} aria-label={`移除项目文件 ${file.filename}`}
                    onClick={() => setPendingProjectFiles(current => current.filter(item => item.project_file_id !== file.project_file_id))}>×</button>
                </li>)}
              </ul>}
              {pendingProjectFiles.length > 0 && uploadProgress && <p role="status">{uploadProgress}</p>}
              {pendingUploadFiles.length > 0 && (
                <p className="composer-file-notice" role="status">
                  {uploadProgress || "发送时上传并解析 · 每个文件不超过 20 MiB · 暂不支持扫描件与图片"}
                </p>
              )}
              <div className={`agent-config-shelf ${executionMode === "agent" ? "is-visible" : ""}`} aria-label="Agent 工作流设置" aria-hidden={executionMode !== "agent"} inert={executionMode !== "agent"}>
                  <div className="agent-config-item">
                    <span>执行</span>
                    <CompactSelect
                      label="工作 Agent 最大并行数"
                      value={String(runningAgent?.max_parallel_agents ?? maxParallelAgents)}
                      options={[
                        { value: "1", label: "串行" },
                        { value: "2", label: "并行 2" },
                      ]}
                      disabled={showStopAction}
                      onChange={(value) => setMaxParallelAgents(value === "2" ? 2 : 1)}
                    />
                  </div>
                  <div className="agent-config-item">
                    <span>审核</span>
                    <CompactSelect
                      label="Agent 审核策略"
                      value={runningAgent?.review_policy ?? reviewPolicy}
                      options={[
                        { value: "always", label: "始终审核" },
                        { value: "on_verification_failure", label: "失败时审核" },
                        { value: "never", label: "不审核" },
                      ]}
                      disabled={showStopAction}
                      onChange={(value) => setReviewPolicy(value as ReviewPolicy)}
                    />
                  </div>
                </div>
              <div className="composer-toolbar">
                <div className="composer-config-controls">
                  <div className="composer-mode-row" aria-label="执行模式">
                    <button
                      className={executionMode === "response" ? "active" : ""}
                      disabled={showStopAction}
                      onClick={() => chooseExecutionMode("response")}
                    >
                      快速回复
                    </button>
                    <button
                      className={executionMode === "agent" ? "active" : ""}
                      disabled={showStopAction}
                      onClick={() => chooseExecutionMode("agent")}
                    >
                      Agent
                    </button>
                  </div>
                  <div className="composer-file-control">
                    <FilePickerButton
                      selectedFileCount={pendingUploadFiles.length}
                      disabled={isSending}
                      onFilesSelected={handlePendingFilesSelected}
                    />
                    <FileLibrary disabled={isSending} compact />
                    {activeSession?.project_id && <ProjectAttachmentPicker key={activeSession.session_id}
                      projectId={activeSession.project_id} selected={pendingProjectFiles}
                      disabled={isSending || pendingProjectFiles.length + pendingUploadFiles.length >= 10}
                      onSelect={file => setPendingProjectFiles(current => [...current, file])} />}
                  </div>
                  {reasoningOptions && (reasoningOptions.supported_efforts.length > 0 || reasoningOptions.supports_disable) && (
                    <ReasoningSettings
                      effort={reasoningEffort}
                      allowAutomatic={followDefault}
                      supportedEfforts={reasoningOptions.supported_efforts}
                      supportsDisable={reasoningOptions.supports_disable}
                      displayPolicy={reasoningDisplayPolicy}
                      presentationCapability={
                        executionMode === "response"
                          ? selectedReasoningCapabilities?.presentation ?? "none"
                          : "none"
                      }
                      disabled={isSending}
                      onEffortChange={setReasoningEffort}
                      onDisplayPolicyChange={handleReasoningDisplayPolicyChange}
                    />
                  )}
                </div>
                <div className="composer-actions">
                  <ModelPicker
                    catalog={providerCatalog}
                    catalogState={providerCatalogState}
                    selectedProvider={selectedProvider}
                    selectedModel={selectedModel}
                    followDefault={followDefault}
                    disabled={isSending}
                    onRetry={() => void loadProviderCatalog()}
                    onChange={(provider, model, automatic = false) => {
                      setFollowDefault(automatic);
                      setSelectedProvider(provider);
                      setSelectedModel(model);
                      if (workspacePrincipal) {
                        writeModelPreference(window.localStorage, workspacePrincipal.user_id, automatic ? null : { provider, model });
                      }
                      const nextReasoningPolicy =
                        providerCatalog.reasoning_policies_by_provider_model?.[provider]?.[model];
                      setReasoningEffort((current) => nextReasoningPolicy
                        ? resolveModelReasoningSelection(nextReasoningPolicy, current, automatic)
                        : "auto");
                      const nextReasoningCapabilities =
                        providerCatalog.reasoning_capabilities_by_provider_model?.[provider]?.[
                          model
                        ];
                      applyReasoningDisplayPolicyForModel(
                        nextReasoningCapabilities?.presentation ?? "none",
                      );
                    }}
                  />
                  <button className="send-button" disabled={isCancellingWorkflow || (!showStopAction && (isConversationSubmissionBlocked || !draft.trim() || !isModelSelectionAllowed(providerCatalog, selectedProvider, selectedModel)))} onClick={() => (showStopAction ? handleStop() : void handleSend())} aria-label={showStopAction ? executionMode === "agent" && !canStopRestoredQuickRun ? "取消工作流" : "停止生成" : "发送消息"}>{showStopAction ? "■" : "↑"}</button>
                </div>
              </div>
              </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {isPersonalSettingsOpen && (
        <PersonalSettingsDialog
          projectId={activeSession?.project_id ?? undefined}
          principal={workspacePrincipal}
          onDisplayNameChanged={(displayName) => setWorkspacePrincipal(current =>
            current && current.login_session_id === workspacePrincipal.login_session_id
              ? { ...current, display_name: displayName } : current)}
          onClose={closePersonalSettings}
          onLogout={handleLogout}
        />
      )}

      <aside className={`inspector ${isInspectorOpen ? "is-open" : ""}`} aria-label="运行详情" inert={!isInspectorOpen}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            setIsInspectorOpen(false);
            document.querySelector<HTMLButtonElement>(".detail-toggle")?.focus();
          }
        }}>
        <div className="inspector-header">
          <div>
            <h2>运行详情</h2>
            <p className="eyebrow">{isInspectingHistoricalRun && evidenceRun?.run_id !== run?.run_id ? "历史回复" : "当前回复"}</p>
            {isInspectingHistoricalRun && (
              <button className="evidence-current-button" onClick={showCurrentRunEvidence}>
                返回当前运行
              </button>
            )}
          </div>
          <button className="icon-button" onClick={() => setIsInspectorOpen(false)} aria-label="关闭运行详情">×</button>
        </div>

        {isInspectingHistoricalRun && inspectedRunEvidenceState === "loading" && (
          <p className="evidence-load-state" role="status">正在读取所选回复的持久化证据…</p>
        )}
        {isInspectingHistoricalRun && inspectedRunEvidenceState === "error" && (
          <div className="error-banner" role="alert">
            <strong>运行证据读取失败</strong>
            <p>{inspectedRunEvidenceError}</p>
          </div>
        )}

        {evidenceWorkflow && <>
          <div className="evidence-tabs" aria-label="运行详情视图">
            <button type="button" aria-pressed={evidenceTab === "sources"} onClick={() => setEvidenceTab("sources")}>
              结论与来源
              {evidenceClaimCount > 0 && <span className="evidence-tab-count">{evidenceClaimCount}</span>}
            </button>
            <button type="button" aria-pressed={evidenceTab === "process"} onClick={() => setEvidenceTab("process")}>运行过程</button>
          </div>
          {isInspectorOpen && evidenceTab === "sources" && <>
            {["failed", "cancelled", "outcome_unknown"].includes(evidenceWorkflow.status) && <p className="claim-source-warning claim-execution-warning" role="status">本次执行未正常完成。以下仅展示已提交的阶段结论，详情请查看运行过程。</p>}
            <ClaimEvidencePanel key={evidenceWorkflow.workflow_execution_id} workflowId={evidenceWorkflow.workflow_execution_id}
              nodes={evidenceWorkflowNodes}
              running={["pending", "running"].includes(evidenceWorkflow.status)}
              activeCitation={
                focusedClaim?.workflowExecutionId === evidenceWorkflow.workflow_execution_id
                  ? focusedClaim
                  : null
              }
            />
            <button type="button" className="claim-technical-button" onClick={() => setEvidenceTab("process")}>运行过程与技术记录</button>
          </>}
        </>}
        {(!evidenceWorkflow || evidenceTab === "process") && <>
        <section className={`run-overview ${isEvidenceEmpty ? "is-empty" : ""}`} aria-label="运行概览" data-state={evidenceWorkflow?.status ?? evidenceRun?.status ?? "idle"}>
          <div className="run-state">
            <div className={`status-emblem ${evidenceRun?.status === "failed" || evidenceWorkflow?.status === "failed" || evidenceWorkflow?.status === "outcome_unknown" ? "is-failed" : ""}`}>{evidenceRun?.status === "failed" || evidenceWorkflow?.status === "failed" || evidenceWorkflow?.status === "outcome_unknown" ? "!" : evidenceRun ? "✓" : "·"}</div>
            <div className="run-state-copy">
              <strong>{evidenceWorkflow ? agentWorkflowStatusLabel(evidenceWorkflow.status)
                : isInspectingHistoricalRun ? evidenceRun ? runStatusLabel(evidenceRun.status) : "等待证据"
                : assistantSaveFailed ? "响应已生成，保存失败"
                : assistantSaved ? lastAssistantMessage?.truncated ? "响应达到上限，部分内容已保存" : "响应已保存"
                : evidenceRun || isSending ? statusLabel : "等待首次运行"}</strong>
              {isInspectingHistoricalRun && <p>所选回复的只读快照，不改变当前工作台</p>}
            </div>
            {evidenceRun && <time>{formatTime(evidenceRun.updated_at)}</time>}
          </div>

          {!isEvidenceEmpty && (
            <div className="run-metrics" aria-label="运行指标">
              <article className="run-metric">
                <span>总耗时</span>
                <strong>{evidenceRun ? formatDuration(evidenceRun) : "—"}</strong>
              </article>
              <article className="run-metric">
                <span>累计 Token</span>
                <strong>{formatTokenTotal(evidenceUsage)}</strong>
                <small>{evidenceUsage ? `输入 ${formatTokenCount(evidenceUsage.input)} · 输出 ${formatTokenCount(evidenceUsage.output)}` : "用量待确认"}</small>
              </article>
              <article className="run-metric">
                <span>预估费用</span>
                <strong>{formatCost(evidenceUsage?.cost)}</strong>
              </article>
              <article className="run-metric">
                <span>模型调用</span>
                <strong>{evidenceWorkflow ? evidenceWorkflow.model_call_count : quickCallCount}</strong>
                <small>{evidenceWorkflow
                  ? evidenceWorkflow.max_model_calls ? `上限 ${evidenceWorkflow.max_model_calls} 次` : "未设调用上限"
                  : quickCallCount === "—" ? "等待调用" : "不含传输重试"}</small>
              </article>
            </div>
          )}
        </section>

        {evidenceWorkflow ? (
          <AgentWorkflowPanel
            workflow={evidenceWorkflow}
            events={evidenceEventState.events}
            nodes={evidenceWorkflowNodes}
            reasoningBlocksByAttemptId={evidenceReasoningBlocks}
            hasEventGap={evidenceEventState.hasGap}
            isCancelling={isCancellingWorkflow}
            onCancel={isInspectingHistoricalRun ? undefined : () => void handleCancelAgentWorkflow()}
          />
        ) : (
          <>
        <section className="inspector-section">
          <div className="section-title"><h3>模型调用</h3>{!isEvidenceEmpty && <span>{evidenceAttemptId ? "已关联" : "等待"}</span>}</div>
          {!isEvidenceEmpty && <dl className="detail-list">
            <div><dt>Provider</dt><dd>{(evidenceModelFacts?.provider ?? (isInspectingHistoricalRun ? "" : selectedProvider)) || "—"}</dd></div>
            <div><dt>Model</dt><dd>{(evidenceModelFacts?.model ?? (isInspectingHistoricalRun ? "" : selectedModel)) || "—"}</dd></div>
            <div><dt>输入 Token</dt><dd>{formatTokenCount(evidenceUsage?.input)}</dd></div>
            <div><dt>输出 Token</dt><dd>{formatTokenCount(evidenceUsage?.output)}</dd></div>
            <div><dt>请求状态</dt><dd className={evidenceRun?.status === "failed" ? "error-text" : "success-text"}>{isInspectingHistoricalRun ? evidenceRun ? runStatusLabel(evidenceRun.status) : "等待" : statusLabel}</dd></div>
          </dl>}
          {(isInspectingHistoricalRun
            ? evidenceAttemptId ? evidenceReasoningBlocks[evidenceAttemptId] ?? [] : []
            : lastAssistantMessage?.reasoningBlocks ?? []).map((presentation) => (
            <ReasoningView
              key={`trajectory-${presentation.block_id}`}
              presentation={presentation}
              mode="trajectory"
            />
          ))}
        </section>

        <section className="inspector-section timeline-section">
          <div className="section-title"><h3>运行时间线</h3>{!isEvidenceEmpty && <span>{evidenceRun ? "服务端事实" : "暂无事件"}</span>}</div>
          <ol className="timeline">
            <li className={evidenceRun ? "complete" : "pending"}><i /><div><strong>请求已接收</strong>{!isEvidenceEmpty && <small>{evidenceRun ? formatTime(evidenceRun.created_at) : "等待"}</small>}</div></li>
            <li className={evidenceRun?.started_at ? "complete" : "pending"}><i /><div><strong>模型生成</strong>{!isEvidenceEmpty && <small>{evidenceRun?.status === "running" ? "服务端处理中" : evidenceRun?.started_at ? "已开始" : "等待"}</small>}</div></li>
            <li className={evidenceUsage ? "complete" : "pending"}><i /><div><strong>用量已确认</strong>{!isEvidenceEmpty && <small>{evidenceUsage ? `${formatTokenTotal(evidenceUsage)} tokens` : "等待"}</small>}</div></li>
            <li className={evidenceRun?.status === "completed" ? "complete" : evidenceRun?.status === "failed" ? "failed" : "pending"}><i /><div><strong>模型响应完成</strong>{!isEvidenceEmpty && <small>{evidenceRun?.status === "completed" ? "已完成" : evidenceRun?.status === "failed" ? "失败" : "等待"}</small>}</div></li>
            <li className={isInspectingHistoricalRun ? evidenceRun?.status === "completed" ? "complete" : "pending" : assistantSaveFailed ? "failed" : assistantSaved ? "complete" : "pending"}><i /><div><strong>{!isInspectingHistoricalRun && assistantSaveFailed ? "响应保存失败" : "响应已保存"}</strong>{!isEvidenceEmpty && <small>{isInspectingHistoricalRun ? evidenceRun?.status === "completed" ? "已完成" : "等待" : assistantSaveFailed ? "需要重试" : assistantSaved ? "已完成" : "等待"}</small>}</div></li>
          </ol>
        </section>

          </>
        )}
        {(displayedContextEvidenceState !== "empty" || isEvidenceEmpty) && (
          <ContextEvidencePanel
            evidence={displayedContextEvidence}
            state={displayedContextEvidenceState}
            errorMessage={displayedContextEvidenceError}
            cumulativeInputTokens={evidenceUsage?.input}
          />
        )}
        </>}
        {!isInspectingHistoricalRun && errorMessage
          && !(agentWorkflow?.error?.public_message && errorMessage.includes(agentWorkflow.error.public_message))
          && <div className="error-banner" role="alert"><strong>需要处理</strong><p>{errorMessage}</p></div>}
      </aside>
    </main>
  );
}
