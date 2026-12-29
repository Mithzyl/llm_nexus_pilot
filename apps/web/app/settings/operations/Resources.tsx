import { useState, type FormEvent } from "react";
import { NexusApiError, nexusFetch } from "../../../lib/api";
import { type Page, Pager, Pending, prefix, pageSize, quantity, reason, time, useReport } from "./reports";
import styles from "./operations.module.css";

type Application = {
  application_id: string; owners: string[]; enabled: boolean; models: string[] | null;
  interfaces: string[] | null; capabilities: string[]; requests_per_minute: number | null;
  token_limit: number | null;
  usage: { attempts: number; input_tokens: number; output_tokens: number;
    unconfirmed_attempts: number; held_tokens: number };
};

/** Distinguish reported use from the outstanding reservations of each application. */
export function Applications({ revision }: { revision: number }) {
  const [offset, setOffset] = useState(0);
  const report = useReport<Page<Application>>(
    "applications?offset=" + offset + "&limit=" + pageSize, revision);
  if (!report.data) return <Pending report={report} />;
  return <>
    {!report.data.items.length && <p>暂无已登记的应用。</p>}
    {report.data.items.map(app => <section key={app.application_id} className={styles.resource}>
      <h2>{app.application_id} <small>{app.enabled ? "已启用" : "已停用"}</small></h2>
      <p>负责人：{app.owners.join("、") || "未指定"}</p>
      <p>可委派入口：{app.interfaces?.join("、") || "未配置"} · 模型范围：{app.models?.join("、") || "未配置"}</p>
      <p>可选能力：{app.capabilities.join("、") || "无"}</p>
      <p>模型调用 {quantity(app.usage.attempts)} 次 · 已知用量 {quantity(app.usage.input_tokens + app.usage.output_tokens)} Token
        {app.models && <> · 总额度 {app.token_limit === null ? "不限" : quantity(app.token_limit)}
          {" · 每分钟请求 "}{app.requests_per_minute ?? "不限"}</>}</p>
      {app.usage.unconfirmed_attempts > 0 && <p className={styles.warn}>
        {app.usage.unconfirmed_attempts} 次用量待确认，预留 {quantity(app.usage.held_tokens)} Token</p>}
    </section>)}
    <Pager offset={offset} more={report.data.has_more} onChange={setOffset} />
  </>;
}

type Pool = { pool_id: string; display_name: string; enabled: boolean; version: number };
type Member = {
  model_id: string; model_identifier: string; provider: string; enabled: boolean;
  priority: number; max_concurrency: number | null; active: number; blocked_reasons: string[];
  cooldown_until: string | null; requirements: Record<string, boolean | number>;
  health: {status: string; observed_at: string | null; reason: string | null};
};
type Configuration = Pool & { members: Member[]; requirements: Member["requirements"] };

/** Show only required features; false means no constraint, not a missing capability. */
function requirements(values: Member["requirements"]) {
  const labels: Record<string,string> = {
    requires_streaming: "流式", requires_tools: "工具", requires_structured_output: "结构化输出",
    requires_vision: "视觉", requires_caching: "缓存",
  };
  const list = Object.keys(labels).filter(k => values[k]).map(k => labels[k]);
  if (Number(values.min_context_window) > 1) list.push("上下文 ≥ " + values.min_context_window);
  return list.join("、") || "无额外限制";
}

/** Change a single existing binding, never retry an ambiguous write or reload over a conflict. */
function MemberEditor({ pool, member, close, saved }: {
  pool: Pool; member: Member; close: () => void; saved: (version: number) => void;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  /** Send a versioned edit only on explicit submission; blank capacity means no limit. */
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const input = new FormData(event.currentTarget);
    setPending(true);
    try {
      const updated = await nexusFetch<Pool>(prefix + "/pools/" + pool.pool_id, {
        method: "PATCH", body: JSON.stringify({
          expected_version: pool.version, model_id: member.model_id,
          enabled: input.has("enabled"), priority: Number(input.get("priority")),
          max_concurrency: input.get("capacity") ? Number(input.get("capacity")) : null,
        }),
      });
      saved(updated.version);
    } catch (e) {
      const code = e instanceof NexusApiError ? e.status : null;
      setError(code === 409 ? "已有更新，请刷新后再编辑。" :
        code === 422 ? "配置无效，请检查数值和成员可用性。启用的池至少需要一个启用成员。" :
        code === 401 || code === 403 ? "无更新权限，请重新登录并检查授权。" :
        "未能确认保存结果，请先刷新核对。");
      setPending(false);
    }
  }
  return <form className={styles.editor} onSubmit={save}>
    <label>优先级（小者优先）<input type="number" name="priority" min="1" max="10000"
      required defaultValue={member.priority} /></label>
    <label>并发上限（留空不限）<input type="number" name="capacity" min="1" max="2147483647"
      defaultValue={member.max_concurrency ?? ""} /></label>
    <label><input type="checkbox" name="enabled" defaultChecked={member.enabled} /> 启用成员</label>
    <button className={styles.primary} disabled={pending}>保存调整</button>
    <button type="button" onClick={close} disabled={pending}>取消</button>
    {error && <p role="alert">{error}</p>}
  </form>;
}

/** Load health and occupancy only for the selected pool. */
function Members({ id, revision }: {id: string; revision: number}) {
  const [edit, setEdit] = useState("");
  const [savedVersion, setSavedVersion] = useState(0);
  const report = useReport<Configuration>("pools/" + id, revision + savedVersion);
  const pool = report.data;
  if (!pool) return <Pending report={report} />;
  return <section className={styles.resource}>
    <h2>{pool.display_name} <small>{id} · 版本 {pool.version} · {pool.enabled ? "已启用" : "已停用"}</small></h2>
    <p className={styles.muted}>池要求：{requirements(pool.requirements)}。健康状态来自近期调用，不主动探测。</p>
    {savedVersion > 0 && <p className={styles.good} role="status">已保存版本 {savedVersion}</p>}
    {!pool.members.length && <p>尚未添加成员。</p>}
    {pool.members.map(m => <div key={m.model_id} className={styles.member}>
      <div className={styles.memberRow}>
        <span><strong>{m.provider}/{m.model_identifier}</strong>
          <small>成员要求：{requirements(m.requirements)}</small></span>
        <span>优先级 {m.priority}<small>{m.enabled ? "已启用" : "已停用"}</small></span>
        <span>并发 {m.active} / {m.max_concurrency ?? "不限"}
          <small className={m.blocked_reasons.length ? styles.warn : ""}>
            {m.blocked_reasons.map(reason).join("、") || "可参与路由"}</small></span>
        <span className={m.health.status === "healthy" ? styles.good : ""}>
          {m.health.status === "unknown" ? "暂无观测" : m.health.status === "healthy" ? "近期成功" : "近期异常"}
          {m.health.reason && " · " + reason(m.health.reason)}
          <small>{m.cooldown_until ? "冷却至 " + time(m.cooldown_until) : time(m.health.observed_at)}</small>
        </span>
        <button disabled={!!edit} onClick={() => setEdit(m.model_id)}>调整</button>
      </div>
      {edit === m.model_id && <MemberEditor pool={pool} member={m} close={() => setEdit("")}
        saved={version => {setEdit(""); setSavedVersion(version);}} />}
    </div>)}
  </section>;
}

/** Keep the pool list independent of the public alias and of application model grants. */
export function Pools({ revision }: {revision: number}) {
  const [offset, setOffset] = useState(0);
  const [selected, select] = useState("");
  const report = useReport<Page<Pool>>("pools?offset=" + offset + "&limit=" + pageSize, revision);
  if (!report.data) return <Pending report={report} />;
  const items = report.data.items;
  const id = selected || items[0]?.pool_id;
  return <>
    {!items.length && <p>暂无已登记的模型池。</p>}
    {items.length > 1 && <select className={styles.picker} aria-label="选择模型池"
      value={id} onChange={e => select(e.target.value)}>
      {items.map(p => <option key={p.pool_id} value={p.pool_id}>{p.display_name} · {p.pool_id}</option>)}
    </select>}
    {id && <Members id={id} key={id} revision={revision} />}
    <Pager offset={offset} more={report.data.has_more} onChange={n => {select("");setOffset(n);}} />
  </>;
}
