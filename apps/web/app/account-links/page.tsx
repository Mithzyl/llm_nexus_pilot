"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { AuthenticationGate } from "../../components/auth/AuthenticationGate";
import { getCurrentWorkspacePrincipal, nexusFetch, NexusApiError } from "../../lib/api";
import { Icon } from "../../components/workspace/Icon";
import { WorkspaceShell } from "../../components/workspace/WorkspaceShell";
import { useApplicationKeys } from "../../components/settings/useApplicationKeys";
import { applicationName } from "../../lib/key-display";
import { applicationRoleLabel } from "../../lib/application-management";
import ui from "../../components/workspace/workspace.module.css";
import styles from "./applications.module.css";
import type { WorkspacePrincipal } from "../../lib/types";

type ApplicationAccount = {application_id: string; external_user_id: string};
type AccountLink = ApplicationAccount & {link_id: string; status: string; version: number};

/** Confirm a fragment-only App ticket and manage associations without sharing business data. */
export default function AccountLinksPage() {
  const [principal, setPrincipal] = useState<WorkspacePrincipal | null>(null);
  const [checking, setChecking] = useState(true);
  const [ticket, setTicket] = useState("");
  const [preview, setPreview] = useState<ApplicationAccount | null>(null);
  const [links, setLinks] = useState<AccountLink[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const browser = principal?.authentication_method === "browser_session";
  const inventory = useApplicationKeys(browser ? principal.user_id : undefined);

  useEffect(() => {
    let active = true;
    const value = new URLSearchParams(window.location.hash.slice(1)).get("ticket") ?? "";
    void getCurrentWorkspacePrincipal().then(user => { if (active) setPrincipal(user); })
      .catch(failure => {
        if (active && !(failure instanceof NexusApiError && failure.status === 401))
          setError("无法确认登录状态，请稍后重试。");
      }).finally(() => {
        if (!active) return;
        if (value && !/^[A-Za-z0-9_-]{32,128}$/.test(value)) setError("绑定请求无效，请从应用重新发起。");
        else setTicket(value);
        setChecking(false);
      });
    /** Accept a newly opened App request even when only this page's URL fragment changes. */
    function updateTicket() {
      const next = new URLSearchParams(window.location.hash.slice(1)).get("ticket") ?? "";
      setPreview(null); setError(""); setLoading(true);
      if (next && !/^[A-Za-z0-9_-]{32,128}$/.test(next)) {
        setTicket(""); setError("绑定请求无效，请从应用重新发起。"); setLoading(false); return;
      }
      setTicket(next);
    }
    window.addEventListener("hashchange", updateTicket);
    return () => {active = false; window.removeEventListener("hashchange", updateTicket);};
  }, []);

  useEffect(() => {
    if (principal?.authentication_method !== "browser_session") return;
    const controller = new AbortController();
    void Promise.allSettled([
      nexusFetch<{items: AccountLink[]}>("me/account-links", {signal: controller.signal}),
      ticket ? nexusFetch<ApplicationAccount>("me/account-links/preview", {
        method: "POST", body: JSON.stringify({ticket}), signal: controller.signal,
      }) : Promise.resolve(null),
    ]).then(([saved, pending]) => {
      if (controller.signal.aborted) return;
      if (saved.status === "fulfilled") setLinks(saved.value.items);
      if (pending.status === "fulfilled") setPreview(pending.value);
      if (saved.status === "rejected") setError("无法读取已有账号关联，请刷新重试。");
      else if (pending.status === "rejected") setError("绑定请求已失效或已经使用，请先查看下方已有记录。");
    }).finally(() => {if (!controller.signal.aborted) setLoading(false);});
    return () => controller.abort();
  }, [principal, ticket]);

  /** Drop only the pending local confirmation, leaving saved associations untouched. */
  function cancelPending() {
    window.history.replaceState(null, "", "/account-links");
    setTicket(""); setPreview(null); setError("");
  }

  /** Consume explicit consent once; a lost response remains an error until saved links reload. */
  async function confirm() {
    if (!preview || !ticket || busy) return;
    setBusy(true); setError("");
    try {
      await nexusFetch("me/account-links/confirm", {method: "POST", body: JSON.stringify({ticket})});
      window.history.replaceState(null, "", "/account-links");
      setTicket(""); setPreview(null); setNotice("账号已关联。记忆共享仍需单独设置。");
    } catch {setError("未能确认绑定结果，请刷新查看已有记录；不要重复创建账号。");}
    finally {setBusy(false);}
  }

  /** Revoke only after explaining that original accounts and historical data remain intact. */
  async function revoke(item: AccountLink) {
    if (busy || !window.confirm(`解除与${applicationName(item.application_id)}账号的关联？相关跨端授权将失效，原账号及数据保留。`)) return;
    setBusy(true); setError("");
    try {
      const result = await nexusFetch<{status: string; version: number}>("me/account-links/revoke", {
        method: "POST", body: JSON.stringify({link_id: item.link_id}),
      });
      setLinks(current => current.map(row => row.link_id === item.link_id ? {...row, ...result} : row));
      setNotice("账号关联已解除。");
    } catch {setError("解除结果尚未确认，请刷新后查看。");}
    finally {setBusy(false);}
  }

  if (checking || !principal && !error) return <AuthenticationGate isChecking={checking} onAuthenticated={setPrincipal} />;
  return <WorkspaceShell active="apps">
    <div className={ui.reading}>
      <header className={ui.heading}>
        <div><h1>应用</h1><p>分别管理账号关联和应用接入权限。</p></div>
      </header>
      {error && <p className={styles.error} role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {!browser ? <div className={ui.empty}>
        <Icon name="lock" size={28}/><h2>需要登录个人账号</h2><p>本机模式不能确认账号关联或查看应用密钥。</p>
      </div> : <>
        {preview && <section aria-label="待确认关联" className={styles.pending}>
          <h2>确认关联 · {applicationName(preview.application_id)}</h2>
          <p>应用账号：{preview.external_user_id}</p>
          <p>仅在这是你自己的账号时确认。关联不会合并历史数据，也不会自动共享记忆。</p>
          <div className={styles.buttons}>
            <button className={ui.primary} disabled={busy} onClick={() => void confirm()}>确认关联这两个账号</button>
            <button className={ui.secondary} disabled={busy} onClick={cancelPending}>取消</button>
          </div>
        </section>}
        <section className={styles.group} aria-label="应用账号关联">
          <header><h2>关联的账号</h2>
            <p>当前 Nexus 账号：{principal.display_name}。如需关联，请从对应应用发起。</p>
          </header>
          <div className={styles.rows}>
            {loading && <p role="status">正在读取关联信息…</p>}
            {!loading && !links.length && !error && !preview && <p className={styles.empty}>尚无已关联账号。</p>}
            {links.map(item => <article key={item.link_id} className={styles.row}>
              <Icon name="link" size={20}/>
              <div><h3>{applicationName(item.application_id)}</h3>
                <p>应用账号：{item.external_user_id}</p></div>
              <span data-enabled={item.status === "active"}>{item.status === "active" ? "已关联" : "已解除"}</span>
              {item.status === "active" && <button className={ui.textButton} disabled={busy}
                onClick={() => void revoke(item)}>解除关联</button>}
            </article>)}
          </div>
        </section>
        <section className={styles.group} aria-label="应用接入权限">
          <header>
            <h2>已授权的应用</h2>
            <p>按应用分配角色。关联账号不会获得密钥或成员管理权限。</p>
          </header>
          <div className={styles.rows}>
            {inventory.loading ? <p role="status">正在核对授权…</p> : inventory.failed ?
                  <p role="alert" className={styles.error}>授权信息暂时不可用。<button
                className={ui.textButton} onClick={inventory.refresh}>重试</button></p> :
              inventory.items.length === 0 ? <p className={styles.empty}>暂无授权。请向应用负责人提供个人设置中的 Nexus 用户标识。</p> :
                inventory.items.map(app => <article key={app.application_id} className={styles.row}>
                  <Icon name="apps" size={20}/>
                  <div><h3>{applicationName(app.application_id)}</h3>
                    <p>{applicationRoleLabel(app.role)} · {app.keys.length} 条密钥记录</p></div>
                  <span data-enabled={app.is_enabled}>{app.is_enabled ? "已启用" : "已停用"}</span>
                  <Link className={ui.secondary} href={`/settings/keys?view=apps&app=${encodeURIComponent(app.application_id)}`}>
                    {app.role === "owner" ? "管理应用" : app.role === "developer" ? "管理开发密钥" : "查看密钥"}
                    <Icon name="open" size={14}/></Link>
                </article>)}
          </div>
        </section>
        <section className={styles.group} aria-label="应用记忆">
          <header><h2>应用记忆</h2><p>这里只能查看由 Nexus 托管的内容。应用自己保存的记忆仍在应用内管理。</p></header>
          <div className={styles.rows}>
            {["personal_assistant", "retail"].map(entry =>
              <Link key={entry} className={styles.memoryLink} href={`/settings/memory?entry=${entry}`}>
                <Icon name="memory" size={20}/>{applicationName(entry)} · 托管记忆<Icon name="next" size={16}/>
              </Link>
            )}
          </div>
        </section>
      </>}
    </div>
  </WorkspaceShell>;
}
