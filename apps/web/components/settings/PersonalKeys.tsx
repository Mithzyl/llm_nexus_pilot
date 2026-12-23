"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { createPersonalApiKey, listPersonalApiKeys, revokePersonalApiKey } from "../../lib/api";
import { withoutPlaintext } from "../../lib/key-display";
import type { PersonalApiKey, PersonalApiKeyCreated } from "../../lib/types";
import { Icon } from "../workspace/Icon";
import ui from "../workspace/workspace.module.css";
import { KeyRecords } from "./KeyRecords";
import styles from "./keys.module.css";

/** Mount per signed-in user and section; navigating away discards any one-time plaintext. */
export function PersonalKeys({ compact = false }: { compact?: boolean }) {
  const [apiKeys, setApiKeys] = useState<PersonalApiKey[]>([]);
  const [apiKeysState, setApiKeysState] = useState<"loading" | "ready" | "error">("loading");
  const [apiKeysError, setApiKeysError] = useState<string | null>(null);
  const [createdKey, setCreatedKey] = useState<PersonalApiKeyCreated | null>(null);
  const [keyName, setKeyName] = useState("");
  const [keyScopes, setKeyScopes] = useState<Array<"read" | "execute">>(["read", "execute"]);
  const [keyExpiresAt, setKeyExpiresAt] = useState("");
  const [isCreatingKey, setIsCreatingKey] = useState(false);
  const [revokingKeyId, setRevokingKeyId] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState(false);


  const [creating, setCreating] = useState(compact);
  const [offset, setOffset] = useState<number | null>(null);
  const [reload, setReload] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const generation = useRef(0);

  useEffect(() => {
    const request = ++generation.current;
    void listPersonalApiKeys().then(items => {
      if (generation.current !== request) return;
      setApiKeys(items);
      setOffset(items.length === 50 ? 50 : null);
      setApiKeysState("ready");
    }).catch(() => {
      if (generation.current !== request) return;
      setApiKeysState("error");
      setApiKeysError("无法读取个人密钥，请重试。");
    });
    /** Invalidate in-flight creation replies when a document moves into the back-forward cache. */
    function hideSecret() {
      generation.current++;
      setCreatedKey(null);
      setIsCreatingKey(false);
      setCopiedKey(false);
    }
    /** Do not keep stale credential metadata when the browser restores an older document. */
    function restore(event: PageTransitionEvent) {
      if (event.persisted) {
        setApiKeysState("loading");
        setReload(value => value + 1);
      }
    }
    window.addEventListener("pagehide", hideSecret);
    window.addEventListener("pageshow", restore);
    return () => {
      generation.current = request + 1;
      window.removeEventListener("pagehide", hideSecret);
      window.removeEventListener("pageshow", restore);
    };
  }, [reload]);

  /** Append each page once, keeping pending creation and revocation separate. */
  async function loadMore() {
    if (offset === null || loadingMore) return;
    setLoadingMore(true); setApiKeysError(null);
    try {
      const page = await listPersonalApiKeys(offset);
      setApiKeys(current => [...current, ...page.filter(key =>
        !current.some(prev => prev.api_key_id === key.api_key_id))]);
      setOffset(page.length === 50 ? offset + page.length : null);
    } catch { setApiKeysError("无法读取更多密钥，请重试。"); }
    finally { setLoadingMore(false); }
  }
  /** Create a named personal credential and retain its plaintext only in this component. */
  async function handleCreateApiKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isCreatingKey || createdKey || loadingMore) return;
    const request = generation.current;
    const name = keyName.trim();
    if (!name) {
      setApiKeysError("请输入 API Key 名称。");
      return;
    }
    if (keyScopes.length === 0) {
      setApiKeysError("至少选择一种权限。");
      return;
    }
    const expiresAt = keyExpiresAt ? new Date(keyExpiresAt) : null;
    if (expiresAt && (!Number.isFinite(expiresAt.getTime()) || expiresAt.getTime() <= Date.now())) {
      setApiKeysError("到期时间必须晚于当前时间。");
      return;
    }

    setIsCreatingKey(true);
    setApiKeysError(null);
    setCopiedKey(false);
    try {
      const created = await createPersonalApiKey({
        name,
        scopes: keyScopes,
        expires_at: expiresAt?.toISOString() ?? null,
      });
      if (generation.current !== request) return;
      setApiKeys((current) => [withoutPlaintext(created), ...current]);
      setOffset(previous => previous === null ? null : previous + 1);
      setCreating(false);
      setCreatedKey(created);
      setKeyName("");
      setKeyExpiresAt("");
    } catch {
      setApiKeysError("创建结果未确认，请先刷新列表核对。");
    } finally {
      setIsCreatingKey(false);
    }
  }

  /** Copy a one-time key through the Clipboard API without storing it elsewhere. */
  async function handleCopyCreatedKey() {
    if (!createdKey) return;
    try {
      await navigator.clipboard.writeText(createdKey.key);
      setCopiedKey(true);
    } catch {
      setApiKeysError("无法写入剪贴板，请手动选择密钥文本。");
    }
  }

  /** Revoke one credential after explicit confirmation; history remains visible. */
  async function handleRevokeApiKey(apiKey: PersonalApiKey) {
    if (apiKey.revoked_at || revokingKeyId) return;
    if (!window.confirm(`撤销“${apiKey.name}”？已在途任务不会因此中止。`)) return;
    setRevokingKeyId(apiKey.api_key_id);
    setApiKeysError(null);
    try {
      await revokePersonalApiKey(apiKey.api_key_id);
      setApiKeys((current) => current.map((item) => (
        item.api_key_id === apiKey.api_key_id
          ? { ...item, revoked_at: new Date().toISOString() }
          : item
      )));
      if (createdKey?.api_key_id === apiKey.api_key_id) setCreatedKey(null);
    } catch {
      setApiKeysError("撤销结果未确认，请先刷新列表核对。");
    } finally {
      setRevokingKeyId(null);
    }
  }


  return <section className={styles.keyArea} aria-label="个人 API Key">
    <div className={styles.sectionHead}>
      <div>
        <h2>个人 API Key</h2>
        <p>仅以你的身份调用，完整密钥只在创建时显示一次。</p>
      </div>
      <div className={styles.actions}>
        {compact && <Link href="/settings/keys" className={ui.textButton}>全部密钥<Icon name="open" size={15}/></Link>}
        {!creating && !createdKey && <button className={ui.primary} onClick={() => setCreating(true)}
          disabled={loadingMore || apiKeysState !== "ready"}><Icon name="add" size={16}/>新建密钥</button>}
      </div>
    </div>
    {apiKeysError && <div className={styles.error} role="alert">
      {apiKeysError}
      <button className={ui.textButton} onClick={() => {
        setApiKeysError(null); setApiKeysState("loading"); setReload(value => value + 1);
      }}>刷新列表</button>
    </div>}
    {apiKeysState === "loading" && <p role="status">正在读取密钥…</p>}
    {createdKey && <section className={styles.once} role="status">
      <div><strong>仅显示一次 · {createdKey.name}</strong>
        <button type="button" className={ui.secondary} onClick={() => void handleCopyCreatedKey()}>
          <Icon name={copiedKey ? "check" : "copy"} size={16}/>{copiedKey ? "已复制" : "复制密钥"}
        </button></div>
      <code>{createdKey.key}</code>
      <div><span>请立即保存。关闭后无法找回原文。</span>
        <button type="button" className={ui.textButton} onClick={() => {
          setCreatedKey(null); setCopiedKey(false); setApiKeysError(null);
        }}>已保存，关闭</button>
      </div>
    </section>}
    {apiKeysState === "ready" && creating && (
      <form className={`settings-form ${styles.creation}`} onSubmit={(event) => void handleCreateApiKey(event)}>
        <div className="settings-form-grid">
          <label>
            <span>名称</span>
            <input
              value={keyName}
              onChange={(event) => setKeyName(event.target.value)}
              maxLength={128}
              placeholder="例如：自动化脚本"
            />
          </label>
          <label>
            <span>到期时间（可选）</span>
            <input
              type="datetime-local"
              value={keyExpiresAt}
              onChange={(event) => setKeyExpiresAt(event.target.value)}
            />
          </label>
        </div>
        <fieldset>
          <legend>权限</legend>
          <label className="settings-check">
            <input
              type="checkbox"
              checked={keyScopes.includes("read")}
              onChange={(event) => setKeyScopes((current) => (
                event.target.checked
                  ? current.includes("read") ? current : [...current, "read"]
                  : current.filter((scope) => scope !== "read")
              ))}
            />
            <span><strong>read</strong><small>读取当前用户允许的资源</small></span>
          </label>
          <label className="settings-check">
            <input
              type="checkbox"
              checked={keyScopes.includes("execute")}
              onChange={(event) => setKeyScopes((current) => (
                event.target.checked
                  ? current.includes("execute") ? current : [...current, "execute"]
                  : current.filter((scope) => scope !== "execute")
              ))}
            />
            <span><strong>execute</strong><small>创建运行并执行允许的操作</small></span>
          </label>
        </fieldset>
        <div className="settings-form-footer">
          <p>密钥原文只在创建成功时显示一次，之后只能看到掩码。</p>
          <button type="button" disabled={isCreatingKey} className={styles.cancel}
            onClick={() => {setCreating(false); setApiKeysError(null);}}>取消</button>
          <button type="submit" disabled={isCreatingKey}>
            {isCreatingKey ? "创建中…" : "创建 API Key"}
          </button>
        </div>
      </form>
    )}
    {apiKeysState === "ready" && <KeyRecords items={apiKeys} compact={compact}
      action={item => !item.revoked_at &&
        <button className={styles.revoke} disabled={!!revokingKeyId} onClick={() => void handleRevokeApiKey(item)}>
          {revokingKeyId === item.api_key_id ? "撤销中…" : "撤销密钥"}
        </button>}
      more={offset !== null && <button className={ui.textButton} disabled={loadingMore || isCreatingKey}
        onClick={() => void loadMore()}>{loadingMore ? "读取中…" : "加载更多密钥"}</button>} />}
  </section>;
}
