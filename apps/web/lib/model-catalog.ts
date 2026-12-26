import type {
  ComposerReasoningSelection,
  ModelDirectoryEntry,
  ModelReasoningPolicy,
  ProviderCatalog,
  ProviderName,
  SubmittedModel,
} from "./types";

export type ModelSelection = {
  provider: ProviderName | "";
  model: string;
  followDefault?: boolean;
};

/** Keep pool choices separate from the preview model's own, possibly empty, effort profile. */
export function modelDirectoryToProviderCatalog(
  entries: ModelDirectoryEntry[],
): ProviderCatalog {
  const providers: ProviderName[] = [];
  const modelsByProvider: ProviderCatalog["models_by_provider"] = {};
  const reasoningByProviderModel: NonNullable<
    ProviderCatalog["reasoning_capabilities_by_provider_model"]
  > = {};
  const reasoningPoliciesByProviderModel: NonNullable<
    ProviderCatalog["reasoning_policies_by_provider_model"]
  > = {};
  for (const entry of entries) {
    if (!entry.selectable) continue;
    if (!providers.includes(entry.provider)) {
      providers.push(entry.provider);
      modelsByProvider[entry.provider] = [];
      reasoningByProviderModel[entry.provider] = {};
      reasoningPoliciesByProviderModel[entry.provider] = {};
    }
    modelsByProvider[entry.provider]?.push(entry.model_identifier);
    const providerReasoning = reasoningByProviderModel[entry.provider];
    if (providerReasoning) {
      providerReasoning[entry.model_identifier] = entry.reasoning_capabilities;
    }
    const providerReasoningPolicies = reasoningPoliciesByProviderModel[entry.provider];
    if (providerReasoningPolicies) {
      providerReasoningPolicies[entry.model_identifier] = {
        supported_efforts: entry.reasoning_supported_efforts,
        supports_disable: entry.reasoning_supports_disable,
        default_enabled: entry.reasoning_default_enabled,
        default_effort: entry.reasoning_default_effort,
        profile_version: entry.reasoning_profile_version,
      };
    }
  }
  const target = entries.find(entry => entry.is_default && entry.selectable);
  const hasDefaultContract = entries.some(entry => entry.is_default !== undefined);
  return {
    ...(entries.some(entry => entry.pool_routing) ? {pool_routing: true} : {}),
    ...(target?.pool_routing && target.pool_reasoning ? {pool_reasoning: target.pool_reasoning} : {}),
    ...(hasDefaultContract ? {
      platform_default: target ? { provider: target.provider, model: target.model_identifier } : null,
    } : {}),
    providers,
    models_by_provider: modelsByProvider,
    reasoning_capabilities_by_provider_model: reasoningByProviderModel,
    reasoning_policies_by_provider_model: reasoningPoliciesByProviderModel,
  };
}

/** Enter a pool without inherited constraints; keep only compatible settings on fixed models. */
export function resolveModelReasoningSelection(
  policy: ModelReasoningPolicy,
  currentSelection: ComposerReasoningSelection,
  followDefault = false,
): ComposerReasoningSelection {
  if (followDefault) return "auto";
  if (currentSelection === "disabled") {
    if (policy.supports_disable) return currentSelection;
  } else if (currentSelection !== "auto" && policy.supported_efforts.includes(currentSelection)) {
    return currentSelection;
  }
  return policy.default_enabled ? policy.default_effort : "disabled";
}

/** Prefer a fixed preference; only an unpinned selection may follow a pool after a refresh. */
export function resolveInitialModelSelection(catalog: ProviderCatalog, preferred?: ModelSelection | null): ModelSelection {
  if (preferred?.provider && catalog.models_by_provider[preferred.provider]?.includes(preferred.model)) {
    return {provider: preferred.provider, model: preferred.model};
  }
  if (catalog.pool_routing && catalog.platform_default) {
    return {...catalog.platform_default, followDefault: true};
  }
  if (catalog.platform_default !== undefined) {
    return catalog.platform_default ?? { provider: "", model: "" };
  }
  for (const provider of catalog.providers) {
    const firstConfiguredModel = catalog.models_by_provider[provider]?.[0];
    if (firstConfiguredModel) return { provider, model: firstConfiguredModel };
  }
  return { provider: catalog.providers[0] ?? "", model: "" };
}

/** Read a user-scoped model preference; blocked or malformed storage cannot prevent startup. */
export function readModelPreference(storage: Pick<Storage, "getItem">, userId: string): ModelSelection | null {
  try {
    const value = JSON.parse(storage.getItem(`nexuspilot:model:${encodeURIComponent(userId)}`) ?? "null");
    return value && typeof value.provider === "string" && typeof value.model === "string" ? value : null;
  } catch {
    return null;
  }
}

/** Persist only fixed choices. Returning to automatic routing clears the previous preference. */
export function writeModelPreference(storage: Pick<Storage, "setItem">, userId: string, selection: ModelSelection | null): void {
  try {
    storage.setItem(`nexuspilot:model:${encodeURIComponent(userId)}`, JSON.stringify(selection));
  } catch {
    // Model selection remains usable when browser storage is unavailable.
  }
}

/** Keep the exact logical or explicit choice on the wire and in the pending submission. */
export function submissionTarget(provider: ProviderName, model: string, followDefault: boolean): SubmittedModel {
  return followDefault ? {model: "default"} : {provider, model};
}

/** Filter the active provider's configured options with a case-insensitive model query. */
export function filterProviderModels(
  catalog: ProviderCatalog,
  provider: ProviderName | "",
  query: string,
): string[] {
  if (!provider) return [];
  const normalizedQuery = query.trim().toLocaleLowerCase();
  const models = catalog.models_by_provider[provider] ?? [];
  if (!normalizedQuery) return models;
  return models.filter((model) => model.toLocaleLowerCase().includes(normalizedQuery));
}

/** Check a selection against the allowlist; an empty list means the provider is unrestricted. */
export function isModelSelectionAllowed(
  catalog: ProviderCatalog,
  provider: ProviderName | "",
  model: string,
): boolean {
  const normalizedModel = model.trim();
  if (!provider || !normalizedModel || !catalog.providers.includes(provider)) return false;
  const configuredModels = catalog.models_by_provider[provider];
  if (!configuredModels) return false;
  return configuredModels.length === 0 || configuredModels.includes(normalizedModel);
}
