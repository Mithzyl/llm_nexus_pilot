"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent as ReactKeyboardEvent } from "react";

import {
  filterProviderModels,
  isModelSelectionAllowed,
} from "../../lib/model-catalog";
import type { ProviderCatalog, ProviderName } from "../../lib/types";

type ModelPickerProps = {
  catalog: ProviderCatalog;
  catalogState?: "loading" | "ready" | "error";
  selectedProvider: ProviderName | "";
  selectedModel: string;
  followDefault?: boolean;
  disabled?: boolean;
  onChange: (provider: ProviderName, model: string, followDefault?: boolean) => void;
  onRetry?: () => void;
};

const PROVIDER_LABELS: Record<string, string> = {
  deepseek: "DeepSeek",
  strata: "Strata",
  opencode: "OpenCode",
};

/** Convert a provider identifier into the label shown in the picker. */
function providerLabel(provider: ProviderName | ""): string {
  if (!provider) return "未连接";
  return PROVIDER_LABELS[provider]
    ?? provider.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

/** Distinguish automatic selection from a pinned model, even when their current targets match. */
export function ModelPicker({
  catalog,
  catalogState = "ready",
  selectedProvider,
  selectedModel,
  followDefault = false,
  disabled = false,
  onChange,
  onRetry,
}: ModelPickerProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [activeProvider, setActiveProvider] = useState<ProviderName | "">(
    selectedProvider || catalog.providers[0] || "",
  );
  const [query, setQuery] = useState("");
  const [activeModelIndex, setActiveModelIndex] = useState(-1);
  const [isKeyboardNavigating, setIsKeyboardNavigating] = useState(false);
  const pickerRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);

  const configuredModels = activeProvider
    ? catalog.models_by_provider[activeProvider]
    : undefined;
  const filteredModels = useMemo(
    () => filterProviderModels(catalog, activeProvider, query),
    [activeProvider, catalog, query],
  );
  const isUnrestrictedProvider = Boolean(activeProvider) && configuredModels?.length === 0;
  const isSelectionAllowed = isModelSelectionAllowed(
    catalog,
    selectedProvider,
    selectedModel,
  );
  const hasProviders = catalog.providers.length > 0;
  const preview = catalog.pool_routing && catalog.platform_default;
  const isCatalogLoading = catalogState === "loading";
  const isCatalogError = catalogState === "error";
  const unavailableDefault = catalogState === "ready" && hasProviders &&
    !selectedModel && catalog.platform_default === null;
  const triggerStateClass = isCatalogLoading
    ? "is-loading"
    : isCatalogError
      ? "is-error"
      : hasProviders
        ? ""
        : "is-empty";
  const emptySelectionLabel = isCatalogLoading
    ? "正在读取模型"
    : isCatalogError
      ? "模型读取失败"
      : "没有可用模型";

  useEffect(() => {
    if (!isOpen) return;

    /** Close the picker when focus moves through a pointer action outside its boundary. */
    function handlePointerDown(event: PointerEvent) {
      if (!pickerRef.current?.contains(event.target as Node)) setIsOpen(false);
    }

    document.addEventListener("pointerdown", handlePointerDown);
    return () => document.removeEventListener("pointerdown", handlePointerDown);
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const focusFrame = window.requestAnimationFrame(() => searchInputRef.current?.focus());
    return () => window.cancelAnimationFrame(focusFrame);
  }, [isOpen]);

  /** Toggle the menu and synchronize its active provider with the current selection. */
  function handleTriggerClick() {
    if (isCatalogError) {
      onRetry?.();
      return;
    }
    if (isOpen) {
      setIsOpen(false);
      return;
    }
    setActiveProvider(selectedProvider || catalog.providers[0] || "");
    setQuery("");
    setActiveModelIndex(-1);
    setIsKeyboardNavigating(false);
    setIsOpen(true);
  }

  /** Switch the provider view without committing an incomplete model selection. */
  function handleProviderChange(provider: ProviderName) {
    setActiveProvider(provider);
    setQuery("");
    setActiveModelIndex(-1);
    setIsKeyboardNavigating(false);
    searchInputRef.current?.focus();
  }

  /** Commit one allowed selection and close the transient picker surface. */
  function commitSelection(provider: ProviderName, model: string) {
    const normalizedModel = model.trim();
    if (!isModelSelectionAllowed(catalog, provider, normalizedModel)) return;
    onChange(provider, normalizedModel);
    setIsOpen(false);
    setQuery("");
  }

  /** Support Escape, arrow navigation, and Enter selection from the search field. */
  function handleSearchKeyDown(event: ReactKeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      setIsOpen(false);
      return;
    }
    if (event.key === "ArrowDown" && filteredModels.length > 0) {
      event.preventDefault();
      setIsKeyboardNavigating(true);
      setActiveModelIndex((current) => current < 0 ? 0 : Math.min(current + 1, filteredModels.length - 1));
      return;
    }
    if (event.key === "ArrowUp" && filteredModels.length > 0) {
      event.preventDefault();
      setIsKeyboardNavigating(true);
      setActiveModelIndex((current) => current < 0 ? filteredModels.length - 1 : Math.max(current - 1, 0));
      return;
    }
    if (event.key !== "Enter" || !activeProvider) return;
    event.preventDefault();
    if (isUnrestrictedProvider) {
      commitSelection(activeProvider, query);
      return;
    }
    const activeModel = filteredModels[activeModelIndex] ?? filteredModels[0];
    if (activeModel) commitSelection(activeProvider, activeModel);
  }

  return (
    <div className="model-picker" ref={pickerRef}>
      <button
        type="button"
        className={`model-picker-trigger ${isSelectionAllowed ? "" : "is-invalid"} ${triggerStateClass}`}
        onClick={handleTriggerClick}
        disabled={disabled || isCatalogLoading || (!isCatalogError && !hasProviders)}
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-label={
          isCatalogError
            ? "模型读取失败，点击重试"
            : unavailableDefault ? "默认模型不可用，手动选择模型"
            : followDefault ? "选择模型，当前平台默认"
            : `选择模型，当前 ${providerLabel(selectedProvider)} ${selectedModel || "未选择"}`
        }
      >
        <span className="provider-orb" aria-hidden="true"><i /></span>
        <span className="model-picker-current">
          <small>{unavailableDefault ? "默认模型不可用" : providerLabel(selectedProvider)}</small>
          <strong>{followDefault ? "平台默认" : selectedModel || (hasProviders ? "选择模型" : emptySelectionLabel)}</strong>
        </span>
        <span className="model-picker-chevron" aria-hidden="true">⌃</span>
      </button>

      {isOpen && (
        <div className="model-picker-popover" role="dialog" aria-label="选择模型">
          <div className="model-picker-title">
            <strong>选择模型</strong>
            <button type="button" onClick={() => setIsOpen(false)} aria-label="关闭模型选择器">×</button>
          </div>

          {preview && (
            <button type="button" className="model-default-choice" aria-pressed={followDefault}
              onClick={() => {
                onChange(preview.provider, preview.model, true);
                setIsOpen(false);
              }}>
              <strong>平台默认</strong><span>按任务自动选择</span>
              <i aria-hidden="true">{followDefault ? "✓" : "→"}</i>
            </button>
          )}
          <div className="model-provider-tabs" role="tablist" aria-label="模型提供方">
            {catalog.providers.map((provider) => (
              <button
                type="button"
                role="tab"
                aria-selected={provider === activeProvider}
                className={provider === activeProvider ? "active" : ""}
                key={provider}
                onClick={() => handleProviderChange(provider)}
              >
                {providerLabel(provider)}
              </button>
            ))}
          </div>

          <label className="model-search">
            <span aria-hidden="true">⌕</span>
            <input
              ref={searchInputRef}
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
                setActiveModelIndex(-1);
                setIsKeyboardNavigating(false);
              }}
              onKeyDown={handleSearchKeyDown}
              placeholder={isUnrestrictedProvider ? "输入模型名称" : "搜索模型"}
              aria-label={isUnrestrictedProvider ? "输入自定义模型名称" : "搜索模型"}
              autoComplete="off"
              spellCheck={false}
              aria-activedescendant={
                !isUnrestrictedProvider && filteredModels[activeModelIndex]
                  ? `model-option-${activeModelIndex}`
                  : undefined
              }
            />
          </label>

          {isUnrestrictedProvider ? (
            <div className="custom-model-entry">
              <p>此 Provider 未配置模型限制，可填写服务端兼容的模型标识。</p>
              <button
                type="button"
                disabled={!query.trim()}
                onClick={() => activeProvider && commitSelection(activeProvider, query)}
              >
                使用“{query.trim() || "模型名称"}”
              </button>
            </div>
          ) : (
            <div className={`model-option-list ${isKeyboardNavigating ? "is-keyboard" : ""}`} role="listbox" aria-label="可用模型">
              {filteredModels.length > 0 ? filteredModels.map((model, index) => (
                <button
                  type="button"
                  id={`model-option-${index}`}
                  role="option"
                  aria-selected={!followDefault && selectedProvider === activeProvider && selectedModel === model}
                  className={`${index === activeModelIndex ? "is-active" : ""} ${!followDefault && selectedProvider === activeProvider && selectedModel === model ? "is-selected" : ""}`}
                  key={model}
                  onMouseEnter={() => {
                    setActiveModelIndex(index);
                    setIsKeyboardNavigating(false);
                  }}
                  onClick={() => activeProvider && commitSelection(activeProvider, model)}
                >
                  <strong title={model}>{model}</strong>
                  <i aria-hidden="true">{!followDefault && selectedProvider === activeProvider && selectedModel === model ? "✓" : "→"}</i>
                </button>
              )) : (
                <p className="model-option-empty">
                  {configuredModels ? "没有匹配的已配置模型。" : "服务端没有返回该 Provider 的模型合同。"}
                </p>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
