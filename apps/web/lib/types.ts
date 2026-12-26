export type SessionStatus = "active" | "archived";
export type MessageRole = "system" | "user" | "assistant" | "tool";
export type RunStatus =
  | "pending"
  | "running"
  | "completed"
  | "failed"
  | "cancel_requested"
  | "cancelled";

export type WorkspacePrincipal = {
  user_id: string;
  display_name: string;
  authentication_method: "browser_session" | "local_deployment";
  login_session_id: string | null;
  scopes: string[];
};

export type PersonalApiKey = {
  api_key_id: string;
  name: string;
  masked_key: string;
  scopes: Array<"read" | "execute">;
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
};

export type PersonalApiKeyCreated = PersonalApiKey & {
  key: string;
};

export type ApplicationRole = "owner" | "developer" | "viewer";
export type ApplicationMember = {
  user_id: string;
  display_name: string;
  is_active: boolean;
  role: ApplicationRole;
  version: number;
};

/** A browser display record never contains a raw App Key or its verification material. */
export type ApplicationKey = Omit<PersonalApiKey, "api_key_id"> & {
  key_id: string;
  application_id: string;
  interfaces: Array<"standard" | "ecosystem">;
  environment: "production" | "development";
  rotated_from_key_id: string | null;
  can_rotate: boolean;
  can_revoke: boolean;
};

export type ApplicationKeyCreated = ApplicationKey & { key: string };
export type ApplicationKeyRequest = Pick<ApplicationKey, "name" | "scopes" | "interfaces"
  | "environment" | "expires_at"> & { request_id: string };

export type ApplicationKeyInventory = {
  application_id: string;
  role: ApplicationRole;
  issuable_interfaces: ApplicationKey["interfaces"];
  is_enabled: boolean;
  token_limit: number | null;
  requests_per_minute: number | null;
  models: string[];
  keys: ApplicationKey[];
  usage: {
    attempts: number;
    input_tokens: number;
    output_tokens: number;
    held_tokens: number;
    unconfirmed_attempts: number;
  };
};

export type PersonalMemory = {
  entry_id: string;
  source?: { text_origin: string; sources: {quote: string}[] } | null;
  source_run_id?: string | null;
  updated_at?: string;
  version: number;
  status: "active" | "candidate" | "forgotten";
  text?: string;
  sensitive: boolean;
  memory_type?: string;
  typed_data?: Record<string, unknown>;
  app_data?: { namespace: string; schema_version: number; fields: Record<string, unknown> };
};
export type MemorySettings = {
  automatic_native_use?: boolean;
  enabled: boolean; entry_enabled: boolean; version: number;
  mode: "entry" | "inherit" | "disabled";
};
export type MemoryCommand = {
  action: "save" | "correct" | "forget" | "confirm" | "settings" | "undo" | "automatic_sharing";
  key: string; scope?: "personal" | "project";
  text?: string; entry_id?: string; expected_version?: number;
  enabled?: boolean; sensitive?: boolean; confirmed_sensitive?: boolean;
  typed_data?: Record<string, unknown>; confirmed_type?: boolean;
};
export type MemoryPage = { items: PersonalMemory[]; next_offset: number | null };

export type ProviderName =
  | "openai"
  | "deepseek"
  | "anthropic"
  | "gemini"
  | "openai_compatible"
  | "strata"
  | "opencode";

export type ProviderCatalog = {
  providers: ProviderName[];
  pool_routing?: boolean;
  pool_reasoning?: ReasoningOptions;
  /** Absent on older servers; null means no usable default and requires manual selection. */
  platform_default?: { provider: ProviderName; model: string } | null;
  models_by_provider: Partial<Record<ProviderName, string[]>>;
  reasoning_capabilities_by_provider_model?: Partial<
    Record<ProviderName, Record<string, ModelReasoningCapabilities>>
  >;
  reasoning_policies_by_provider_model?: Partial<
    Record<ProviderName, Record<string, ModelReasoningPolicy>>
  >;
};

export type ModelUnavailableReason =
  | "model_disabled"
  | "provider_unavailable"
  | "model_not_allowed"
  | "capability_unknown"
  | "streaming_unsupported"
  | "structured_output_unsupported"
  | "tools_unsupported"
  | "vision_unsupported"
  | "reasoning_profile_invalid";

export type ModelReasoningEffort =
  | "minimal"
  | "low"
  | "medium"
  | "high"
  | "xhigh"
  | "max";

export type ModelReasoningSelection = ModelReasoningEffort | "disabled";

/** "auto" is only a composer choice: never send it as a model effort. */
export type ComposerReasoningSelection = ModelReasoningSelection | "auto";

export type ReasoningOptions = {
  supported_efforts: readonly ModelReasoningEffort[];
  supports_disable: boolean;
};

export type ModelReasoningPolicy = ReasoningOptions & {
  default_enabled: boolean;
  default_effort: ModelReasoningEffort;
  profile_version: string;
};

export type ReasoningConfiguration = {
  enabled: boolean;
  effort?: ModelReasoningEffort;
};

export type ModelDirectoryEntry = {
  model_id: string;
  is_default?: boolean;
  pool_routing?: boolean;
  pool_reasoning?: ReasoningOptions | null;
  provider: ProviderName;
  model_identifier: string;
  display_name: string;
  description: string | null;
  status: "enabled" | "disabled";
  sort_order: number;
  metadata_json: Record<string, unknown>;
  registry_available: boolean;
  selectable: boolean;
  unavailable_reason: ModelUnavailableReason | null;
  catalog_version_id: string | null;
  catalog_version: string | null;
  context_window: number | null;
  supports_tools: boolean | null;
  supports_structured_output: boolean | null;
  supports_vision: boolean | null;
  supports_caching: boolean | null;
  supports_streaming: boolean | null;
  tokenizer_name: string | null;
  tokenizer_version: string | null;
  reasoning_capabilities: ModelReasoningCapabilities;
  reasoning_supported_efforts: ModelReasoningEffort[];
  reasoning_supports_disable: boolean;
  reasoning_default_enabled: boolean;
  reasoning_default_effort: ModelReasoningEffort;
  reasoning_profile_version: string;
};

export type ContextSourceEvidence = {
  source_type: string;
  source_id: string;
  source_version: string | null;
  trust_level: string;
  is_required: boolean;
  token_estimate: number;
  selection_status: "selected" | "excluded";
  exclusion_reason: string | null;
  content_hash: string | null;
};

export type ContextBuildEvidence = {
  context_build_id: string;
  catalog_version_id: string;
  user_id: string;
  session_id: string | null;
  run_id: string | null;
  current_user_message_id: string | null;
  provider: string;
  model: string;
  policy_version: string;
  token_budget: number;
  reserved_output_tokens: number;
  input_token_estimate: number;
  status: "completed" | "failed";
  sources: ContextSourceEvidence[];
  created_at: string;
};

export type ModelReasoningCapabilities = {
  presentation: "raw" | "summary" | "hidden" | "none";
  supports_streaming_presentation: boolean;
  continuation:
    | "raw-reasoning-replay"
    | "encrypted-item-replay"
    | "response-id"
    | "none";
  supports_reasoning_tokens: boolean;
};

export type CursorPage<T> = {
  items: T[];
  next_cursor: string | null;
  has_more: boolean;
  limit: number;
};

export type Session = {
  project_id?: string | null;
  session_id: string;
  user_id: string;
  title: string | null;
  status: SessionStatus;
  created_at: string;
  updated_at: string;
};

export type MessageSummary = {
  message_id: string;
  session_id: string;
  run_id: string | null;
  source_model_attempt_id?: string | null;
  parent_message_id: string | null;
  role: MessageRole;
  content_type: string;
  content_preview: string | null;
  content_uri: string | null;
  sequence: number;
  token_count: number | null;
  created_at: string;
};

export type Message = Omit<MessageSummary, "content_preview"> & {
  content_text: string | null;
  metadata_json: Record<string, unknown> | null;
  reasoning_blocks?: ReasoningBlockSnapshot[];
};

export type Run = {
  run_id: string;
  user_id: string;
  session_id: string | null;
  user_request: string;
  run_type: string;
  status: RunStatus;
  budget_limit: string | number | null;
  cost_used: string | number;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
};

export type ConversationTurn = {
  run: Run;
  message: Message;
};

export type ModelAttempt = {
  attempt_id: string;
  run_id: string;
  task_id: string | null;
  context_build_id: string | null;
  provider: string;
  model: string;
  request_type: string;
  retry_count: number;
  status:
    | "started"
    | "completed"
    | "failed"
    | "timed_out"
    | "cancelled"
    | "outcome_unknown";
  input_tokens: number | null;
  output_tokens: number | null;
  cached_tokens: number | null;
  reasoning_tokens: number | null;
  reasoning_display_policy: "hidden" | "summary-only" | "provider-visible";
  estimated_cost: string | number | null;
  latency_ms: number | null;
  error_code: string | null;
  started_at: string;
  first_visible_token_at: string | null;
  completed_at: string | null;
};

export type RunDetail = Run & {
  tasks: Array<Record<string, unknown>>;
  attempts: ModelAttempt[];
  /** Whole-Run logical calls; older APIs return just the bounded attempts list. */
  model_attempt_count?: number;
  artifacts: Array<Record<string, unknown>>;
  tasks_has_more: boolean;
  attempts_has_more: boolean;
  artifacts_has_more: boolean;
};

export type ResponseUsage = {
  input_tokens: number | null;
  output_tokens: number | null;
  cached_tokens: number | null;
  reasoning_tokens: number | null;
  estimated_cost: string | null;
};

export type ResponseResult = {
  id: string;
  object: "response";
  status: "completed";
  provider: ProviderName;
  model: string;
  output_text: string | null;
  tool_calls: Array<Record<string, unknown>>;
  structured_output: Record<string, unknown> | Array<unknown> | null;
  finish_reason: string;
  reasoning_blocks: ReasoningPresentation[];
  usage: ResponseUsage;
  latency_ms: number;
  provider_request_id: string | null;
};

export type ReasoningBlockStatus = "running" | "completed" | "interrupted";

type ReasoningPresentationBase = {
  block_id: string;
  status: ReasoningBlockStatus;
  reasoning_tokens?: number | null;
};

export type ReasoningPresentation =
  | (ReasoningPresentationBase & {
      kind: "reasoning.raw";
      text: string;
    })
  | (ReasoningPresentationBase & {
      kind: "reasoning.summary";
      text: string;
    })
  | (ReasoningPresentationBase & {
      kind: "reasoning.status";
    });

export type ReasoningBlockSnapshot = ReasoningPresentation & {
  response_id: string;
  started_at: string;
  first_visible_token_at: string | null;
  completed_at: string | null;
  final_event_sequence: number | null;
};

export type ModelResponseEventType =
  | "response.started"
  | "response.text.delta"
  | "response.tool_call.delta"
  | "response.tool.progress"
  | "response.usage"
  | "reasoning.started"
  | "reasoning.raw.delta"
  | "reasoning.summary.delta"
  | "reasoning.completed"
  | "reasoning.interrupted"
  | "response.completed"
  | "response.failed";

export type StreamEvent = {
  schema_version: "conversation-stream.v2" | string;
  event_id: string;
  response_id: string | null;
  run_id: string | null;
  turn_id: string | null;
  step_id: string | null;
  timestamp_ms: number | null;
  type: ModelResponseEventType | string;
  sequence: number;
  data: {
    delta?: string;
    attempt_id?: string;
    response?: ResponseResult;
    assistant_message_id?: string;
    usage?: ResponseUsage;
    block_id?: string;
    kind?: ReasoningPresentation["kind"];
    block?: ReasoningPresentation;
    error?: { type?: string; message?: string };
    [key: string]: unknown;
  };
};

export type ModelResponseEventPage = {
  items: StreamEvent[];
  next_after_sequence: number | null;
  has_more: boolean;
  limit: number;
};

export type AgentWorkflowStatus =
  | "pending"
  | "running"
  | "waiting_for_input"
  | "completed"
  | "failed"
  | "cancelled"
  | "outcome_unknown";

export type AgentWorkflowNodeStatus =
  | "pending"
  | "running"
  | "completed"
  | "skipped"
  | "blocked"
  | "failed"
  | "cancelled"
  | "outcome_unknown";

export type AgentWorkflowEventType =
  | "agent.workflow.started"
  | "agent.answer.delta"
  | "agent.draft.continuation.requested"
  | "agent.workflow.completed"
  | "agent.workflow.failed"
  | "agent.workflow.cancelled"
  | "agent.workflow.outcome_unknown"
  | "agent.node.started"
  | "agent.node.completed"
  | "agent.node.progress"
  | "agent.node.failed"
  | "agent.node.cancelled"
  | "agent.node.outcome_unknown"
  | "agent.node.output_repair.requested"
  | "agent.node.output_repair.completed"
  | "agent.workflow.refinement.requested"
  | "agent.delegation.revision.requested"
  | "agent.workflow.refinement.skipped"
  | "agent.controller.plan_repair.requested"
  | "agent.controller.plan_repair.completed"
  | "agent.controller.plan_repair.skipped";

/** An explicit gateway may itself have a model called "default"; only absence of provider routes. */
export type SubmittedModel = {provider: ProviderName; model: string} | {provider?: never; model: "default"};

export type AgentModelBinding = SubmittedModel & {
  structured_output_mode?: "native_schema" | "prompted_json";
  timeout_seconds?: number;
  max_output_tokens?: number;
};

export type AgentWorkflowCreate = {
  workflow_name: "model_only" | "general_agent";
  workflow_version: "1.0.0" | "1.1.0";
  // The server automatically enables scoped read tools when the turn has attachments.
  execution_profile?: "model_only_v1" | "tool_enabled_v1" | "general_tools_v1";
  idempotency_key: string;
  role_bindings: Partial<
    Record<"controller" | "planner" | "researcher" | "reviewer" | "verifier", AgentModelBinding>
  >;
  reasoning?: ReasoningConfiguration;
  review_policy: "always" | "on_verification_failure" | "never";
  max_nodes: number;
  max_model_calls: number;
  max_parallel_agents: 1 | 2;
  max_workflow_rounds?: 1 | 2;
  wall_time_limit_ms: number;
  stream: boolean;
};

export type AgentWorkflowError = {
  error_code: string;
  error_type: string;
  public_message: string;
  is_retryable: boolean;
  outcome_is_known: boolean;
  details_reference_id: string | null;
};

export type AgentWorkflowUsage = {
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  estimated_cost: string | number;
  model_call_count: number;
  tool_call_count: number;
};

export type AgentWorkflowSummary = {
  workflow_execution_id: string;
  run_id: string;
  workflow_name: string;
  workflow_version: string;
  execution_profile: string;
  review_policy?: AgentWorkflowCreate["review_policy"];
  max_parallel_agents?: 1 | 2;
  status: AgentWorkflowStatus;
  version: number;
  snapshot_version: number;
  current_stage: string | null;
  primary_node_execution_id: string | null;
  active_node_execution_ids: string[];
  model_call_count: number;
  max_model_calls: number;
  node_count: number;
  max_nodes: number;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  error: AgentWorkflowError | null;
};

export type AgentWorkflowNodeOutputType =
  | "general_candidate"
  | "general_delegated_candidate"
  | "general_review"
  | "request_intake"
  | "context_assembly"
  | "controller_plan"
  | "plan_validation"
  | "agent_dispatch"
  | "agent_model_execution"
  | "agent_handoff"
  | "deterministic_verification"
  | "independent_review"
  | "final_synthesis"
  | "workflow_completion";

export type AgentWorkflowNodeOutputMap = {
  general_delegated_candidate: AgentWorkflowNodeOutputMap["general_candidate"];
  general_candidate: {
    schema_version: "general_candidate.v1" | "general_candidate.v2";
    text: string;
    sources: Record<string, FileEvidenceReference>;
    validation_issues: string[];
    units?: Array<{
      unit_id: string;
      kind: "heading" | "prose" | "code";
      // Unicode code-point offsets, not JavaScript UTF-16 indices.
      start_char: number;
      end_char: number;
      text: string;
      source_aliases: string[];
      unknown_source_aliases: string[];
      citation_status: "present" | "missing" | "unknown" | "not_applicable";
      content_verified: false;
    }>;
    read_coverage?: Array<{
      file_id: string;
      filename: string;
      source_hash: string;
      parsed_hash: string;
      parser_version: string;
      source_aliases: string[];
      total_parsed_blocks: number;
      returned_block_ids: string[];
      unreturned_block_count: number;
      all_parsed_blocks_returned: boolean;
      extraction_status: string;
      warnings: string[];
      model_understanding_verified: false;
    }>;
  };
  general_review: {
    schema_version?: "general_review.v1" | "general_review.v2";
    verdict: "supported" | "revise" | "unconfirmed";
    feedback: string;
    candidate_node_id?: string | null;
    decisions?: Array<{
      unit_id: string;
      verdict: "supported" | "revise" | "unconfirmed";
      feedback: string;
      source_aliases: string[];
    }>;
    sources?: Record<string, FileEvidenceReference>;
  };
  request_intake: {
    normalized_objective: string;
    request_type: string;
    complexity: "simple" | "complex";
    requires_decomposition: boolean;
    constraints: string[];
    acceptance_criteria: string[];
    explicit_assumptions: string[];
    clarification_questions: string[];
    required_capabilities: string[];
    unavailable_capabilities: string[];
    requested_output_format: string;
    language: string;
  };
  context_assembly: {
    included_run_id: string;
    included_message_ids: string[];
    included_artifact_ids: string[];
    included_handoff_ids: string[];
    excluded_sources: Array<{ source_type: string; source_id: string | null; reason: string }>;
    input_character_count: number;
    is_truncated: boolean;
    memory_packet_id: null;
  };
  controller_plan: {
    decision_summary: string;
    tasks: Array<{
      task_key: string;
      task_type: string;
      title: string;
      objective: string;
      assigned_role: string;
      required_capabilities: string[];
      expected_output_type: "agent_handoff";
      completion_criteria: string[];
      priority: number;
      timeout_seconds: number;
      max_model_calls: number;
    }>;
    dependencies: Array<{
      task_key: string;
      depends_on_task_key: string;
      dependency_type: "completion";
    }>;
    review_policy: "always" | "on_verification_failure" | "never";
    known_risks: string[];
    unknowns: string[];
  };
  plan_validation: {
    is_valid: boolean;
    checks: Array<{
      check_id: string;
      status: "pass" | "fail";
      error_code: string | null;
      message: string;
      related_task_keys: string[];
    }>;
    topological_task_order: string[];
    cycle_paths: string[][];
    total_task_count: number;
    total_model_call_limit: number;
    capability_gaps: Array<Record<string, string>>;
    relationship_errors: string[];
    rejected_plan_reason: string | null;
  };
  agent_dispatch: {
    created_tasks: Array<{ task_key: string; task_id: string; status: string }>;
    created_agent_runs: Array<{
      task_id: string;
      agent_run_id: string;
      agent_role: string;
      provider: ProviderName;
      model: string;
      status: string;
    }>;
    dispatch_groups: Array<{ group_id: string; agent_run_ids: string[]; concurrency_limit: 1 | 2 }>;
    blocked_tasks: Array<{
      task_key: string;
      task_id: string | null;
      reason_code: string;
      summary: string;
    }>;
    skipped_tasks: Array<{ task_key: string; reason_code: string }>;
    role_model_bindings: Array<{ agent_role: string; provider: ProviderName; model: string }>;
  };
  agent_model_execution: {
    agent_turn_id: string;
    model_attempt_id: string;
    provider: ProviderName;
    model: string;
    response_kind: "structured";
    text_preview: string | null;
    text_artifact_id: string | null;
    structured_output: {
      schema_version?: "worker_evidence.v2";
      claims?: WorkerClaim[];
      unresolved_items?: Array<{ text: string; reason: string; requires_more_reading: boolean }>;
      summary: string;
      confirmed_facts: string[];
      decisions: string[];
      remaining_work: string[];
      risks: string[];
      unknowns: string[];
    };
    requested_tool_calls: [];
    tool_results?: Array<{
      tool_call_id: string;
      tool_name: string;
      version: string | null;
      status: string;
      error_code: string | null;
      file_id: string | null;
    }>;
    finish_reason: string;
    provider_request_id: string | null;
    input_tokens: number | null;
    output_tokens: number | null;
    cached_tokens: number | null;
    estimated_cost: string | number | null;
    latency_ms: number;
    transport_attempt_count: number;
    capability_warnings: string[];
  };
  agent_handoff: {
    agent_handoff_id: string;
    schema_version: "agent_handoff.v1" | "agent_handoff.v2";
    worker_evidence?: { claims: WorkerClaim[] } | null;
    status: "completed" | "partial";
    objective: string;
    confirmed_facts: string[];
    decisions: string[];
    files_read: string[];
    files_changed: string[];
    artifacts: string[];
    tests: string[];
    remaining_work: string[];
    risks: string[];
    unknowns: string[];
    invariants_for_next_agent: string[];
    supersedes_handoff_id: string | null;
  };
  deterministic_verification: {
    verdict: "pass" | "fail" | "unknown";
    checks: Array<{
      check_id: string;
      check_type: string;
      status: "pass" | "fail" | "unknown";
      expected: string;
      actual: string;
      evidence_refs: string[];
      error_code: string | null;
    }>;
    blocking_findings: string[];
    non_blocking_findings: string[];
    verified_claims: string[];
    unverified_claims: string[];
    coverage_summary: string;
    requires_independent_review: boolean;
  };
  independent_review: {
    claim_assessments?: ClaimAssessment[];
    verdict: "pass" | "fail" | "needs_revision";
    score: string | number;
    findings: Array<{
      finding_id: string;
      severity: "error" | "warning" | "info";
      category: string;
      description: string;
      evidence_refs: string[];
      required_action: string | null;
    }>;
    accepted_claims: string[];
    rejected_claims: string[];
    missing_evidence: string[];
    requires_replan: boolean;
    requires_retry: boolean;
    review_summary: string;
    evaluation_ids: string[];
    reviewer_task_id: string;
    reviewer_agent_run_id: string;
    reviewer_model_attempt_id: string;
  };
  final_synthesis: {
    answer_type: "text";
    final_text: string;
    completed_objectives: string[];
    unresolved_items: string[];
    warnings: string[];
    recommended_next_actions: string[];
    source_agent_run_ids: string[];
    source_handoff_ids: string[];
    source_artifact_ids: string[];
    source_evaluation_ids: string[];
    assistant_message_id: string | null;
  };
  workflow_completion: {
    workflow_status: "completed";
    final_node_execution_id: string;
    node_count: number;
    node_counts_by_status: Record<string, number>;
    task_ids: string[];
    agent_run_ids: string[];
    model_attempt_ids: string[];
    tool_call_ids: string[];
    evaluation_ids: string[];
    artifact_ids: string[];
    handoff_ids: string[];
    total_input_tokens: number;
    total_output_tokens: number;
    total_cached_tokens: number;
    total_estimated_cost: string | number;
    total_duration_ms: number;
    remaining_model_calls: number | null;
    final_output_reference: string;
    warnings: string[];
    errors: AgentWorkflowError[];
  };
};

export type AgentWorkflowNodeActivitySummary = {
  schema_version: "node_activity_summary.v1";
  phase: "running" | "completed" | "failed" | "cancelled" | "outcome_unknown";
  text: string;
  source: "deterministic_input" | "typed_output" | "error_contract";
};

type AgentWorkflowNodeBase = {
  schema_version: "agent_workflow_node_result.v1";
  workflow_execution_id: string;
  workflow_name: string;
  workflow_version: string;
  node_execution_id: string;
  node_key: string;
  node_type: string;
  node_version: string;
  node_sequence: number;
  node_attempt: number;
  parent_node_execution_id: string | null;
  run_id: string;
  task_id: string | null;
  agent_run_id: string | null;
  agent_turn_id: string | null;
  agent_role: string | null;
  status: AgentWorkflowNodeStatus;
  input: {
    schema_version: string;
    workflow_round?: number;
    candidate_task_ids?: string[];
    input_hash: string;
    source_node_execution_ids: string[];
    message_ids: string[];
    artifact_ids: string[];
    handoff_ids: string[];
    context_build_id: string | null;
    prompt_release_id: string | null;
  };
  transition: {
    selected_transition: string | null;
    next_node_keys: string[];
    skipped_node_keys: string[];
    condition_summary: string;
  };
  evidence: {
    model_attempt_ids: string[];
    tool_call_ids: string[];
    tool_results?: AgentWorkflowNodeOutputMap["agent_model_execution"]["tool_results"];
    evaluation_ids: string[];
    artifact_ids: string[];
    handoff_ids: string[];
  };
  usage: AgentWorkflowUsage;
  budget: {
    cost_limit: string | number | null;
    cost_used_before: string | number;
    cost_used_after: string | number;
    reserved_estimated_cost: string | number;
    remaining_model_calls: number | null;
    remaining_nodes: number;
    remaining_wall_time_ms: number;
    remaining_cost: string | number | null;
  };
  timing: { started_at: string; completed_at: string | null; duration_ms: number };
  public_view: {
    status_label: string;
    summary: string;
    progress_current: number;
    progress_total: number;
    activity?: AgentWorkflowNodeActivitySummary | null;
  };
  observability: { trace_id: string | null; span_id: string | null };
  warnings: string[];
  error: AgentWorkflowError | null;
  created_at: string;
};

export type FileEvidenceReference = {
  tool_call_id: string;
  result_id: string;
  source_kind?: "file" | "web";
  web_result_id?: string | null;
  file_id?: string | null;
  block_ids: string[];
  source_hash?: string | null;
  parsed_hash?: string | null;
  parser_version?: string | null;
};

export type WorkerClaim = {
  claim_key: string;
  text: string;
  source_type: "file" | "general_knowledge" | "inference";
  kind: "assertion" | "absence";
  scope: "read_blocks" | "parsed_document";
  evidence_refs: FileEvidenceReference[];
};

export type ClaimAssessment = {
  task_id: string;
  claim_key: string;
  verdict: "supported" | "contradicted" | "insufficient_evidence";
  explanation: string;
  evidence_refs: FileEvidenceReference[];
};

export type ClaimSources = {
  sources: Array<{
    filename: string;
    source_kind?: "file" | "web";
    url?: string | null;
    read_by: "worker" | "reviewer";
    source_valid: true;
    has_more: boolean | null;
    total_blocks: number;
    extraction_status: string;
    warnings: string[];
    blocks: Array<{
      text: string;
      url?: string | null;
      title?: string | null;
      cells: string[] | null;
      line_start: number | null;
      line_end: number | null;
      paragraph_number: number | null;
      page_number: number | null;
      table_number: number | null;
      row_number: number | null;
      sheet_name: string | null;
      cell_range: string | null;
      slide_number: number | null;
    }>;
  }>;
};

export type AgentWorkflowNodeResult = {
  [OutputType in AgentWorkflowNodeOutputType]: AgentWorkflowNodeBase & {
    output_type: OutputType;
    output_schema_version: string;
    output: AgentWorkflowNodeOutputMap[OutputType] | null;
  };
}[AgentWorkflowNodeOutputType];

export type AgentWorkflowResult = AgentWorkflowSummary & {
  nodes: AgentWorkflowNodeResult[];
  final_output: AgentWorkflowNodeOutputMap["final_synthesis"] | null;
  completion: AgentWorkflowNodeOutputMap["workflow_completion"] | null;
  aggregate_usage: AgentWorkflowUsage;
  loop_statistics?: {
    workflow_round_count: number;
    refinement_count: number;
    refinement_skipped_count: number;
    output_repair_requested_count: number;
    output_repair_count: number;
    output_repair_succeeded_count: number;
    output_repair_failed_count: number;
    output_repair_pending_count: number;
    output_repair_unknown_count: number;
    // Optional when reading results from servers predating plan-repair accounting.
    plan_repair_requested_count?: number;
    plan_repair_count?: number;
    plan_repair_succeeded_count?: number;
    plan_repair_failed_count?: number;
    plan_repair_cancelled_count?: number;
    plan_repair_pending_count?: number;
    plan_repair_unknown_count?: number;
    plan_repair_skipped_count?: number;
    plan_repair_attempt_ids?: string[];
    plan_repair_usage?: AgentWorkflowUsage;
    repair_attempt_ids: string[];
    repair_usage: AgentWorkflowUsage;
    refinement_usage: AgentWorkflowUsage;
    events: Record<string, unknown>[];
  };
  warnings: string[];
  trace_id: string | null;
};

export type AgentWorkflowEvent = {
  event_id: string;
  event_sequence: number;
  workflow_execution_id: string;
  run_id: string;
  node_execution_id: string | null;
  event_type: AgentWorkflowEventType;
  workflow_status: AgentWorkflowStatus;
  node_status: AgentWorkflowNodeStatus | null;
  occurred_at: string;
  public_summary: string;
  public_payload: Record<string, unknown>;
  trace_id: string | null;
};
