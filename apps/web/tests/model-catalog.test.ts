import assert from "node:assert/strict";
import test from "node:test";

import {
  filterProviderModels,
  isModelSelectionAllowed,
  modelDirectoryToProviderCatalog,
  resolveModelReasoningSelection,
  resolveInitialModelSelection,
  submissionTarget,
  readModelPreference,
  writeModelPreference,
} from "../lib/model-catalog";
import type { ModelDirectoryEntry, ProviderCatalog } from "../lib/types";

const catalog: ProviderCatalog = {
  providers: ["deepseek", "openai_compatible"],
  models_by_provider: {
    deepseek: ["deepseek-v4-flash", "deepseek-v4-pro"],
    openai_compatible: [],
  },
};

/** A catalog preview is not a fixed selection unless the user explicitly chose it. */
test("sends the logical model only for a routed default, including a matching manual choice", () => {
  const target = {provider: "deepseek" as const, model: "deepseek-v4-flash"};
  const routed = {...catalog, platform_default: target, pool_routing: true};
  const initial = resolveInitialModelSelection(routed);
  assert.deepEqual(submissionTarget(target.provider, target.model, !!initial.followDefault),
    {model:"default"});
  const saved = resolveInitialModelSelection(routed, target);
  assert.deepEqual(submissionTarget(target.provider, target.model, !!saved.followDefault), target);
  assert.deepEqual(resolveInitialModelSelection({...catalog, platform_default: target}), target);
});

// Preference storage must not leak between users or fail model loading on invalid data.
test("stores model choices per user and tolerates unavailable storage", () => {
  const values = new Map<string, string>();
  const storage = { getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); } };
  const selection = { provider: "deepseek" as const, model: "deepseek-v4-pro" };
  writeModelPreference(storage, "alice", selection);
  assert.deepEqual(readModelPreference(storage, "alice"), selection);
  assert.equal(readModelPreference(storage, "bob"), null);
  assert.equal(readModelPreference({ getItem: () => "invalid" }, "alice"), null);
  assert.equal(readModelPreference({ getItem: () => { throw new Error("denied"); } }, "alice"), null);
  assert.doesNotThrow(() => writeModelPreference({ setItem: () => { throw new Error("denied"); } }, "alice", selection));
});

// A remembered selection must survive reloads without accepting disabled models.
test("keeps an available preferred model and falls back when it is absent", () => {
  assert.deepEqual(resolveInitialModelSelection(catalog, { provider: "deepseek", model: "deepseek-v4-pro" }),
    { provider: "deepseek", model: "deepseek-v4-pro" });
  assert.deepEqual(resolveInitialModelSelection(catalog, { provider: "deepseek", model: "removed" }),
    { provider: "deepseek", model: "deepseek-v4-flash" });
});

test("selects the first configured provider model from the server catalog", () => {
  assert.deepEqual(resolveInitialModelSelection(catalog), {
    provider: "deepseek",
    model: "deepseek-v4-flash",
  });
});

test("filters only the active provider's configured model options", () => {
  assert.deepEqual(filterProviderModels(catalog, "deepseek", "PRO"), [
    "deepseek-v4-pro",
  ]);
  assert.deepEqual(filterProviderModels(catalog, "openai_compatible", "anything"), []);
});

test("treats an empty allowlist as an unrestricted custom-model provider", () => {
  assert.equal(
    isModelSelectionAllowed(catalog, "openai_compatible", "local-model"),
    true,
  );
  assert.equal(isModelSelectionAllowed(catalog, "deepseek", "unknown-model"), false);
  assert.equal(isModelSelectionAllowed(catalog, "", "deepseek-v4-flash"), false);
  assert.equal(
    isModelSelectionAllowed(
      { providers: ["deepseek"], models_by_provider: {} },
      "deepseek",
      "unknown-model",
    ),
    false,
  );
});

test("builds selectable provider options only from stable available model records", () => {
  const baseEntry: ModelDirectoryEntry = {
    model_id: "model-1",
    provider: "deepseek",
    model_identifier: "deepseek-v4-flash",
    display_name: "DeepSeek V4 Flash",
    description: null,
    status: "enabled",
    sort_order: 10,
    metadata_json: {},
    registry_available: true,
    selectable: true,
    unavailable_reason: null,
    catalog_version_id: "catalog-1",
    catalog_version: "2026-08-27",
    context_window: 65_536,
    supports_tools: true,
    supports_structured_output: true,
    supports_vision: false,
    supports_caching: true,
    supports_streaming: true,
    tokenizer_name: "deepseek",
    tokenizer_version: "v1",
    reasoning_capabilities: {
      presentation: "raw",
      supports_streaming_presentation: true,
      continuation: "raw-reasoning-replay",
      supports_reasoning_tokens: true,
    },
    reasoning_supported_efforts: ["minimal", "medium", "xhigh"],
    reasoning_supports_disable: true,
    reasoning_default_enabled: true,
    reasoning_default_effort: "medium",
    reasoning_profile_version: "reasoning-policy.v1",
  };
  const unavailableEntry: ModelDirectoryEntry = {
    ...baseEntry,
    model_id: "model-2",
    model_identifier: "deepseek-v4-pro",
    selectable: false,
    unavailable_reason: "capability_unknown",
    catalog_version_id: null,
    catalog_version: null,
  };

  // Platform choice outranks catalog order, but never an explicit, available user preference.
  const preferred = { provider: baseEntry.provider, model: baseEntry.model_identifier };
  // Pool options must not turn a provider-default gateway into a manually adjustable model.
  const poolOptions = {supported_efforts: ["medium", "xhigh"] as const, supports_disable: true};
  const routed = modelDirectoryToProviderCatalog([{
    ...baseEntry, is_default: true, pool_routing: true, pool_reasoning: poolOptions,
    reasoning_supported_efforts: [], reasoning_supports_disable: false,
  }]);
  assert.deepEqual(routed.pool_reasoning, poolOptions);
  assert.deepEqual(
    routed.reasoning_policies_by_provider_model?.deepseek?.["deepseek-v4-flash"].supported_efforts,
    [],
  );
  const platform = { ...baseEntry, model_identifier: "another-model", is_default: true };
  const ordered = modelDirectoryToProviderCatalog([{ ...baseEntry, is_default: false }, platform]);
  assert.deepEqual(resolveInitialModelSelection(ordered), {
    provider: platform.provider, model: platform.model_identifier,
  });
  assert.deepEqual(resolveInitialModelSelection(ordered, preferred), preferred);
  const offline = modelDirectoryToProviderCatalog([baseEntry, { ...unavailableEntry, is_default: true }]);
  assert.deepEqual(resolveInitialModelSelection(offline), { provider: "", model: "" });
  assert.deepEqual(resolveInitialModelSelection(offline, preferred), preferred);

  assert.deepEqual(modelDirectoryToProviderCatalog([baseEntry, unavailableEntry]), {
    providers: ["deepseek"],
    models_by_provider: { deepseek: ["deepseek-v4-flash"] },
    reasoning_capabilities_by_provider_model: {
      deepseek: {
        "deepseek-v4-flash": baseEntry.reasoning_capabilities,
      },
    },
    reasoning_policies_by_provider_model: {
      deepseek: {
        "deepseek-v4-flash": {
          supported_efforts: ["minimal", "medium", "xhigh"],
          supports_disable: true,
          default_enabled: true,
          default_effort: "medium",
          profile_version: "reasoning-policy.v1",
        },
      },
    },
  });
});

/** A pinned model's effort must not leak back into an automatic session, even for the same preview. */
test("returning to the pool clears overrides; leaving it uses the fixed model's own policy", () => {
  const policy = {
    supported_efforts: ["medium", "high"] as const, supports_disable: true,
    default_enabled: true, default_effort: "medium" as const, profile_version: "fixed",
  };
  assert.equal(resolveModelReasoningSelection(policy, "high", true), "auto");
  assert.equal(resolveModelReasoningSelection(policy, "disabled", true), "auto");
  assert.equal(resolveModelReasoningSelection(policy, "auto", false), "medium");
});

test("uses the registered model default when the previous reasoning choice is unsupported", () => {
  const policy = {
    supported_efforts: ["minimal", "medium", "xhigh"] as const,
    supports_disable: false,
    default_enabled: true,
    default_effort: "medium" as const,
    profile_version: "reasoning-policy.v1",
  };

  assert.equal(resolveModelReasoningSelection(policy, "high"), "medium");
  assert.equal(resolveModelReasoningSelection(policy, "minimal"), "minimal");
  assert.equal(resolveModelReasoningSelection(policy, "disabled"), "medium");
});

test("preserves disabled reasoning only for models that explicitly support it", () => {
  const policy = {
    supported_efforts: ["medium"] as const,
    supports_disable: true,
    default_enabled: false,
    default_effort: "medium" as const,
    profile_version: "reasoning-policy.v1",
  };

  assert.equal(resolveModelReasoningSelection(policy, "disabled"), "disabled");
  assert.equal(resolveModelReasoningSelection(policy, "xhigh"), "disabled");
});
