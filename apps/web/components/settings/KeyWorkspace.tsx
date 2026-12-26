"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { getCurrentWorkspacePrincipal, NexusApiError } from "../../lib/api";
import { applicationName } from "../../lib/key-display";
import { applicationRoleLabel, overlappingKey } from "../../lib/application-management";
import type { ApplicationKeyInventory, WorkspacePrincipal } from "../../lib/types";
import { AppKeyDialog, type KeyAction } from "./AppKeyDialog";
import { ApplicationMembers } from "./ApplicationMembers";
import management from "./application-management.module.css";
import { AuthenticationGate } from "../auth/AuthenticationGate";
import { WorkspaceShell } from "../workspace/WorkspaceShell";
import { Icon } from "../workspace/Icon";
import { PersonalKeys } from "./PersonalKeys";
import { KeyRecords } from "./KeyRecords";
import { useApplicationKeys } from "./useApplicationKeys";
import ui from "../workspace/workspace.module.css";
import styles from "./keys.module.css";

/** Present default access separately from legacy model restrictions; neither is user-editable. */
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
    <h2>暂无应用授权</h2>
    <p>请联系应用负责人添加你的 Nexus 用户标识。账号关联不授予密钥权限。</p>
    <Link href="/account-links" className={ui.secondary}>查看应用关联<Icon name="open" size={15} /></Link>
    </>}
  </div>;
  const { usage, token_limit: limit, requests_per_minute: rate } = current;
  const tokens = usage.input_tokens + usage.output_tokens;
  return <section className={styles.keyArea} aria-label="应用密钥">
    <div className={styles.sectionHead}>
      <div><h2>App 接入 Key</h2><p>当前角色：{applicationRoleLabel(current.role)} · {
        current.role === "owner" ? "管理成员和密钥" : current.role === "developer" ?
        "管理本人签发的开发密钥" : "仅可查看"}</p></div>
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
      <p>{current.models.includes("default")
        ? "模型入口：平台默认（default）"
        : "可用模型范围：" + current.models.join("、")}</p>
    </div>
    <ApplicationConsole key={current.application_id} app={current} userId={userId} refresh={refresh}/>
  </section>;
}

/** Keep editing, one-time delivery and the member list scoped to one application. */
function ApplicationConsole({app, userId, refresh}: {
  app: ApplicationKeyInventory; userId: string; refresh: () => void;
}) {
  const [members, setMembers] = useState(false);
  const [action, setAction] = useState<KeyAction | null>(null);
  const owner = app.role === "owner";
  const issue = app.is_enabled && (owner || app.role === "developer") && app.issuable_interfaces?.length > 0;
  return <>
    <div className={management.toolbar}>
      {owner ? <div className={management.switcher} aria-label="应用管理">
        <button aria-pressed={!members} onClick={() => setMembers(false)}>接入密钥</button>
        <button aria-pressed={members} onClick={() => setMembers(true)}>成员管理</button>
      </div> : <h3>接入密钥</h3>}
      {!members && issue && <button className={ui.primary}
        onClick={() => setAction({kind:"issue",requestId:crypto.randomUUID()})}>
        <Icon name="add" size={16}/>签发密钥
      </button>}
    </div>
    {members && owner ? <ApplicationMembers app={app.application_id} userId={userId}
      enabled={app.is_enabled} refresh={refresh}/> : <>
      {app.is_enabled && (owner || app.role === "developer") && !issue &&
        <p>平台未开放当前角色可签发的入口。</p>}
      <KeyRecords inactive={!app.is_enabled} items={app.keys} annotation={item => {
        const overlap = overlappingKey(item, app.keys);
        return <small className={management.annotation}>
          {item.environment === "development" ? "开发" : "正式"}
          {overlap === "old" ? " · 旧密钥，切换后撤销" : overlap === "new" ? " · 新密钥，待切换" : ""}
        </small>;
      }} action={item => (item.can_rotate || item.can_revoke) &&
        <div className={management.controls}>
          {item.can_rotate && <button className={ui.secondary} onClick={() => setAction({
            kind:"rotate",target:item,requestId:crypto.randomUUID(),
          })}>轮换密钥</button>}
          {item.can_revoke && <button className={management.remove} onClick={() =>
            setAction({kind:"revoke",target:item})}>
            {overlappingKey(item, app.keys) === "old" ? "撤销旧密钥" : "撤销密钥"}
          </button>}
        </div>} />
    </>}
    {action && <AppKeyDialog app={app} action={action} onClose={reload => {
      setAction(null);
      if (reload) refresh();
    }}/>}
  </>;
}

/** Require a personal browser session for both delegated App management and personal keys. */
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
