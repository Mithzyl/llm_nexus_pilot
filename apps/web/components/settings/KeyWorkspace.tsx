"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { getCurrentWorkspacePrincipal, NexusApiError } from "../../lib/api";
import { applicationName } from "../../lib/key-display";
import type { WorkspacePrincipal } from "../../lib/types";
import { AuthenticationGate } from "../auth/AuthenticationGate";
import { WorkspaceShell } from "../workspace/WorkspaceShell";
import { Icon } from "../workspace/Icon";
import { PersonalKeys } from "./PersonalKeys";
import { KeyRecords } from "./KeyRecords";
import { useApplicationKeys } from "./useApplicationKeys";
import ui from "../workspace/workspace.module.css";
import styles from "./keys.module.css";

/** Display application policy and usage without issuer controls or credentials in the browser. */
function ApplicationKeys({ userId, requestedApp }: { userId: string; requestedApp: string }) {
  const { items, loading, failed, refresh } = useApplicationKeys(userId);
  const router = useRouter();
  const current = requestedApp ? items.find(item => item.application_id === requestedApp) : items[0];
  if (loading) return <p role="status">正在读取授权应用…</p>;
  if (failed) return <div role="alert" className={styles.error}>无法读取应用密钥。
    <button className={ui.textButton} onClick={refresh}>重试</button></div>;
  if (!current) return <div className={ui.empty}>
    <Icon name="lock" size={30} />
    {requestedApp ? <>
      <h2>无法查看该应用</h2>
      <p>该应用不存在，或你没有查看权限。</p>
      <Link className={ui.secondary} href="/settings/keys?view=apps">返回授权列表</Link>
    </> : <>
    <h2>还没有授权你查看的应用</h2>
    <p>应用负责人可请平台管理员为当前账号开通只读权限。关联应用账号不会获得密钥权限。</p>
    <Link href="/account-links" className={ui.secondary}>查看应用关联<Icon name="open" size={15} /></Link>
    </>}
  </div>;
  const { usage, token_limit: limit, requests_per_minute: rate } = current;
  const tokens = usage.input_tokens + usage.output_tokens;
  return <section className={styles.keyArea} aria-label="应用密钥">
    <div className={styles.sectionHead}>
      <div><h2>App 接入 Key</h2><p>仅可查看。签发、轮换和撤销由平台管理员负责。</p></div>
      <div className={styles.actions}>
        <select aria-label="选择应用" value={current.application_id} onChange={event =>
          router.replace(`/settings/keys?view=apps&app=${encodeURIComponent(event.target.value)}`, {scroll: false})}>
          {items.map(app => <option key={app.application_id} value={app.application_id}>
            {applicationName(app.application_id)}
          </option>)}
        </select>
        <button aria-label="刷新应用授权" className={ui.iconButton} onClick={refresh}><Icon name="refresh"/></button>
      </div>
    </div>
    <div className={styles.application}>
      <div className={styles.identity}>
        <code>{current.application_id}</code>
        <span className={styles.state} data-active={current.is_enabled}>{current.is_enabled ? "应用已启用" : "应用已停用"}</span>
      </div>
      {!current.is_enabled && <p>应用已停用，以下密钥均无法发起新调用。</p>}
      <dl className={styles.totals}>
        <div><dt>模型调用</dt><dd>{usage.attempts.toLocaleString()} 次</dd></div>
        <div><dt>已知用量 / 总额度（Token）</dt><dd>
          {tokens.toLocaleString()} <span>/ {limit === null ? "不限" : limit.toLocaleString()}</span>
        </dd></div>
        <div><dt>每分钟请求上限</dt><dd>{rate === null ? "不限" : rate.toLocaleString() + " 次"}</dd></div>
      </dl>
      {(usage.unconfirmed_attempts > 0 || usage.held_tokens > 0) && <p>
        另有 {usage.unconfirmed_attempts} 次调用待确认，预留 {usage.held_tokens.toLocaleString()} Token。
      </p>}
      <p>授权模型：{current.models.join("、")}</p>
    </div>
    <KeyRecords key={current.application_id} inactive={!current.is_enabled} items={current.keys} />
  </section>;
}

/** A browser session is mandatory for both key inventories, including the read-only App view. */
export function KeyWorkspace({ applications, requestedApp }: { applications: boolean; requestedApp: string }) {
  const [principal, setPrincipal] = useState<WorkspacePrincipal | null>(null);
  const [checking, setChecking] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void getCurrentWorkspacePrincipal().then(identity => {
      if (active) setPrincipal(identity);
    }).catch(failure => {
      if (active && !(failure instanceof NexusApiError && failure.status === 401))
        setError("暂时无法读取账号，请重试。");
    }).finally(() => { if (active) setChecking(false); });
    return () => { active = false; };
  }, []);
  if (!principal) return <AuthenticationGate isChecking={checking}
    unavailableMessage={error} onAuthenticated={setPrincipal} />;
  return <WorkspaceShell active="keys">
    <div className={ui.reading}>
      <header className={ui.heading}>
        <h1>API Key</h1>
        <span className={styles.user}><Icon name="person" size={16}/>{principal.display_name}</span>
      </header>
      {principal.authentication_method !== "browser_session" ?
        <div className={ui.empty}><Icon name="lock" size={30}/>
          <h2>请使用个人账号登录</h2><p>本机单用户模式不提供密钥查看和签发。</p>
        </div> :
        <>
          <nav className={styles.tabs} aria-label="密钥归属">
            <Link href="/settings/keys" aria-current={!applications ? "page" : undefined}>个人密钥</Link>
            <Link href="/settings/keys?view=apps" aria-current={applications ? "page" : undefined}>应用密钥</Link>
          </nav>
          {applications ? <ApplicationKeys requestedApp={requestedApp}
            userId={principal.user_id}/> : <PersonalKeys key={principal.user_id}/>}
        </>}
    </div>
  </WorkspaceShell>;
}
