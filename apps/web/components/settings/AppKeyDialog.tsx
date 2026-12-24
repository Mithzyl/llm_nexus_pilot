"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { applicationExpiry, issueAppKey, revokeAppKey, rotateAppKey } from "../../lib/application-management";
import { applicationName, localDate } from "../../lib/key-display";
import { NexusApiError } from "../../lib/api";
import type { ApplicationKey, ApplicationKeyCreated, ApplicationKeyInventory } from "../../lib/types";
import { Icon } from "../workspace/Icon";
import ui from "../workspace/workspace.module.css";
import styles from "./application-management.module.css";

export type KeyAction = { kind: "issue"; requestId: string }
  | { kind: "rotate"; target: ApplicationKey; requestId: string }
  | { kind: "revoke"; target: ApplicationKey };

/** Only a successful issuing operation mounts this local view; never send the secret to the list. */
function SecretHandoff({ result, rotated, close }: {
  result: ApplicationKeyCreated; rotated: boolean; close: () => void;
}) {
  const [visible, setVisible] = useState(false);
  const [copy, setCopy] = useState<"idle" | "copied" | "failed">("idle");
  const [saved, setSaved] = useState(false);

  /** Copy only after an explicit click; browsers without clipboard support can reveal locally. */
  async function copyKey() {
    try {
      await navigator.clipboard.writeText(result.key);
      setCopy("copied");
    } catch { setCopy("failed"); }
  }

  return <>
    <h2 id="app-key-title">{rotated ? "新密钥已签发" : "应用密钥已签发"}</h2>
    <p>请立即保存到应用服务端。关闭或离开此页面后无法再次查看完整密钥。</p>
    <div className={styles.secret}>
      <code>{visible ? result.key : result.masked_key}</code>
      <div className={styles.controls}>
        <button type="button" className={ui.secondary} onClick={() => setVisible(!visible)}>
          {visible ? "隐藏原文" : "显示原文"}
        </button>
        <button type="button" className={ui.primary} onClick={() => void copyKey()}>
          <Icon name={copy === "copied" ? "check" : "copy"} size={15}/>
          {copy === "copied" ? "已复制" : "复制密钥"}
        </button>
      </div>
    </div>
    {copy === "failed" && <p role="alert">复制失败，请显示原文后手动复制。</p>}
    {rotated && <p>旧密钥仍然有效。请先替换服务端配置并验证，再在列表中撤销旧密钥。</p>}
    <label className={styles.choice}>
      <input type="checkbox" checked={saved} onChange={event => setSaved(event.target.checked)}/>
      我已保存新密钥
    </label>
    <footer><button type="button" disabled={!saved} className={ui.primary} onClick={close}>完成</button></footer>
  </>;
}

/** Open one native modal for a single selected application, with a stable issuance ID. */
export function AppKeyDialog({ app, action, onClose }: {
  app: ApplicationKeyInventory; action: KeyAction; onClose: (reload: boolean) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [result, setResult] = useState<ApplicationKeyCreated | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [uncertain, setUncertain] = useState(false);
  const [production, setProduction] = useState(app.role === "owner");
  const interfaces = app.issuable_interfaces.filter(name => production || name === "standard");
  const appId = app.application_id;
  const appName = applicationName(appId);
  const title = action.kind === "issue" ? "签发应用密钥" :
    action.kind === "rotate" ? "轮换密钥" : "撤销密钥";
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    /** Release the local secret even if a browser freezes this page in its navigation cache. */
    function hide() { setResult(null); node.close(); }
    window.addEventListener("pagehide", hide);
    return () => { node.close(); window.removeEventListener("pagehide", hide); };
  }, []);

  /** Read options only on issuance. Rotation and revocation always use the displayed row. */
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || result || uncertain) return;
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      if (action.kind === "revoke") {
        await revokeAppKey(appId, action.target.key_id);
        onClose(true);
        return;
      }
      if (action.kind === "rotate") {
        setResult(await rotateAppKey(appId, action.target.key_id, action.requestId));
        return;
      }

      const name = String(form.get("name") ?? "").trim();
      const expires = applicationExpiry(String(form.get("expires") ?? ""));
      const selected = interfaces.filter(value => form.getAll("interfaces").includes(value));
      const scopes = (["read", "execute"] as const).filter(value => form.getAll("scopes").includes(value));
      if (!name || !selected.length || !scopes.length) {
        setError("请填写密钥名称，并至少选择一个调用入口和一项权限。");
        return;
      }
      if (expires === undefined) {
        setError("到期时间必须晚于当前时间。");
        return;
      }
      setResult(await issueAppKey(appId, {
        name, environment: production ? "production" : "development", interfaces: selected,
        scopes, expires_at: expires, request_id: action.requestId,
      }));
    } catch (failure) {
      const status = failure instanceof NexusApiError ? failure.status : 0;
      if (status === 422) setError("请检查名称、调用入口、权限与到期时间。");
      else {
        setUncertain(true);
        setError(status === 401 || status === 403 || status === 404
          ? "登录已失效、授权已变化或无法访问该密钥，请刷新列表。"
          : status === 409 ? "操作已处理或密钥状态已变化，请刷新列表核对。"
          : "操作结果尚未确认，请先核对列表，不要重复签发。");
      }
    } finally { setBusy(false); }
  }

  return <dialog className={styles.dialog} ref={dialog} aria-labelledby="app-key-title"
    onCancel={event => {
      event.preventDefault();
      if (!busy && (!result || window.confirm("关闭后将无法取回密钥原文，确认关闭？")))
        onClose(!!result || uncertain);
    }}>
    <p className={styles.subtitle}>{appName}{appName !== appId && ` · ${appId}`}</p>
    {result ? <SecretHandoff result={result} rotated={action.kind === "rotate"} close={() => onClose(true)} /> :
    <form onSubmit={event => void submit(event)}>
      <h2 id="app-key-title">{title}</h2>
      {action.kind === "issue" ? <fieldset disabled={busy || uncertain} className={styles.issue}>
        <label>密钥名称<input name="name" placeholder="例如：服务端主密钥" maxLength={128} required /></label>
        {app.role === "owner" && interfaces.length > 0 && app.issuable_interfaces.includes("standard") ?
          <label>用途<select value={production ? "production" : "development"}
            onChange={event => setProduction(event.target.value === "production")}>
            <option value="production">正式环境</option>
            <option value="development">开发环境</option>
          </select></label> : <p>用途：{production ? "正式环境" : "开发环境"}</p>}
        <fieldset key={String(production)}>
          <legend>调用入口</legend>
          {interfaces.map(item => <label className={styles.choice} key={item}>
            <input type="checkbox" name="interfaces" value={item}
              defaultChecked={item === "standard" || interfaces.length === 1} />
            {item === "standard" ? "标准 AI" : "深度接入 · 允许代表应用用户调用"}
          </label>)}
        </fieldset>
        <fieldset>
          <legend>权限</legend>
          <label className={styles.choice}><input type="checkbox" name="scopes" value="read" defaultChecked />读取</label>
          <label className={styles.choice}><input type="checkbox" name="scopes" value="execute" />执行</label>
        </fieldset>
        <label>到期时间（本地时间，可选）<input type="datetime-local" name="expires" /></label>
        <p>同一应用的密钥共用模型额度。密钥只能保存在服务端。</p>
      </fieldset> : <>
        <div className={styles.target}><strong>{action.target.name}</strong><code>{action.target.masked_key}</code></div>
        {action.kind === "rotate" ?
          <p>新密钥沿用原用途、权限、调用入口及到期时间（{localDate(action.target.expires_at, "长期有效", true)}）。
            旧密钥不会自动撤销，请在服务端切换成功后再撤销。</p> :
          <p>使用此密钥的新请求将被拒绝。请确认依赖它的服务已经切换。撤销不可恢复，其他密钥不受影响。</p>}
      </>}
      {error && <p role="alert" className={styles.error}>{error}</p>}
      <footer>
        <button type="button" disabled={busy} className={ui.secondary}
          onClick={() => onClose(uncertain)}>{uncertain ? "刷新列表" : "取消"}</button>
        {!uncertain && <button type="submit" className={action.kind === "revoke" ? styles.danger : ui.primary}
          disabled={busy}>{busy ? "提交中…" : action.kind === "issue" ? "确认签发" :
            action.kind === "rotate" ? "签发替换密钥" : "确认撤销"}</button>}
      </footer>
    </form>}
  </dialog>;
}
