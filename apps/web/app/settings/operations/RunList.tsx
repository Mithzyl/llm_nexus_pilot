import { Fragment, useState } from "react";
import { type Page, Pager, Pending, pageSize, quantity, reason, time, useReport } from "./reports";
import styles from "./operations.module.css";

const origins: Record<string, string> = {
  standalone: "独立生成",
  standard: "标准 API", quick: "快速回复", agent: "Agent", app: "应用工作流", other: "其他",
};
const states: Record<string, string> = {
  running: "运行中", completed: "已完成", failed: "失败", cancelled: "已取消",
  pending: "待启动", cancel_requested: "正在取消", active_call: "有在途调用", unknown: "有未知结果",
};
const executionStates: Record<string, string> = {
  ...states, outcome_unknown: "结果未知", started: "在途", succeeded: "成功",
  timed_out: "超时", queued: "排队中", waiting_for_input: "等待输入", waiting_for_approval: "等待批准",
};
type Row = {
  source: string; run_id: string; status: string; application_id: string | null;
  elapsed_ms: number | null; created_at: string; has_active: boolean; has_unknown: boolean;
  target: string | null; attempt_count: number; tool_count: number;
  rejected_attempt_id: string | null;
};
type Detail = Row & {
  pool_id: string | null; pool_version: number | null; interruption: string | null;
  workflow_execution_id: string | null; workflow_status: string | null; quick_status: string | null;
  decisions: { selected: string; excluded: Record<string,string[]>; reason: string | null }[];
  attempts: { attempt_id: string; provider: string; model: string; status: string;
    elapsed_ms: number | null; error_code: string | null; input_tokens: number | null;
    output_tokens: number | null; estimated_cost: string | null }[];
  tools: { tool_name: string; status: string; attempt_id: string;
    elapsed_ms: number | null; tool_call_id: string }[];
  has_more: boolean;
};

/** SQL times can be rounded to seconds; a tied timestamp does not mean zero latency. */
function duration(ms: number | null) {
  if (ms === null || ms < 0) return "—";
  return ms === 0 ? "< 1 s" : ms < 1000 ? ms + " ms" : (ms / 1000).toFixed(1) + " s";
}

/** Use the stored route and call IDs; never infer replays from a count alone. */
export function RunDetails({ id, revision }: { id: string; revision: number }) {
  const [offset, setOffset] = useState(0);
  const report = useReport<Detail>("runs/" + id + "?offset=" + offset, revision);
  const data = report.data;
  if (!data) return <Pending report={report} />;
  const execution = data.workflow_status ?? data.quick_status;
  return <div className={styles.detail} id={"run-" + id}>
    <p>运行编号 <code>{id}</code></p>
    {data.workflow_execution_id && <p>工作流 <code>{data.workflow_execution_id}</code></p>}
    {execution && <p>执行状态：{executionStates[execution] ?? execution}</p>}
    {data.interruption && <p className={styles.warn}>{reason(data.interruption)}，未自动重放。</p>}
    {data.has_unknown && <p className={styles.warn}>部分调用结果未知，不能据此确定是否计费。</p>}
    <h3>模型路由 {data.pool_id && <small>{data.pool_id} · 版本 {data.pool_version}</small>}</h3>
    {data.decisions.length === 0 && <p>未记录模型池决策。</p>}
    {data.decisions.map((step, i) => <div key={i}>
      <strong>{i ? "改选" : "首选"} · {step.selected}</strong>
      {step.reason && <span>（前次：{reason(step.reason)}）</span>}
      {Object.entries(step.excluded).map(([target, errors]) =>
        <p className={styles.muted} key={target}>排除 {target}：{errors.map(reason).join("、")}</p>)}
    </div>)}
    <h3>模型调用 · {data.attempt_count}</h3>
    {data.attempts.map(call => <div className={styles.attempt} key={call.attempt_id}>
      <div><strong>{call.provider}/{call.model}</strong>
        <p><code>{call.attempt_id}</code></p></div>
      <div>{executionStates[call.status] ?? call.status} · {duration(call.elapsed_ms)}
        {call.error_code && <p className={styles.warn}>{reason(call.error_code)}</p>}</div>
      <div>输入 {quantity(call.input_tokens)} / 输出 {quantity(call.output_tokens)} Token
        <p>预估费用 {call.estimated_cost ?? "待确认"}</p></div>
    </div>)}
    {data.tool_count > 0 && <h3>工具执行 · {data.tool_count}</h3>}
    {data.tools.map(tool => <div key={tool.tool_call_id} className={styles.attempt}>
      <div><strong>{tool.tool_name}</strong><p><code>{tool.tool_call_id}</code></p></div>
      <span>{executionStates[tool.status] ?? tool.status} · {duration(tool.elapsed_ms)}</span>
      <span>关联调用 <code>{tool.attempt_id}</code></span>
    </div>)}
    <Pager size={50} offset={offset} more={data.has_more} onChange={setOffset} />
  </div>;
}

/** Browse structural records without navigating to anyone's conversation. */
export function RunList({ revision }: { revision: number }) {
  const [filters, setFilters] = useState({ source: "", status: "", run_id: "" });
  const [offset, setOffset] = useState(0);
  const [selected, select] = useState("");
  const params = new URLSearchParams({limit: String(pageSize), offset: String(offset)});
  for (const [name, value] of Object.entries(filters)) if (value) params.set(name, value);
  const report = useReport<Page<Row>>("runs?" + params, revision);

  /** Reset paging and old selection when changing the result set. */
  function filter(change: Partial<typeof filters>) {
    setFilters(previous => ({...previous, ...change}));
    select("");
    setOffset(0);
  }

  return <>
    <form className={styles.filters} onSubmit={event => {
      event.preventDefault();
      filter({run_id: String(new FormData(event.currentTarget).get("run") ?? "").trim()});
    }}>
      <select aria-label="调用来源" value={filters.source}
        onChange={e => filter({source:e.target.value})}>
        <option value="">全部来源</option>
        {Object.entries(origins).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      </select>
      <select aria-label="运行状态" value={filters.status}
        onChange={e => filter({status:e.target.value})}>
        <option value="">全部状态</option>
        {Object.entries(states).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      </select>
      <input type="search" name="run" maxLength={36} placeholder="完整运行编号" aria-label="运行编号" />
      <button>查询</button>
      {filters.run_id && <button type="reset" onClick={() => filter({run_id:""})}>清除编号</button>}
    </form>
    {!report.data ? <Pending report={report} /> : <>
      <div className={styles.columns} aria-hidden="true">
        <span>来源 / 运行编号</span><span>状态</span><span>路由目标</span>
        <span>模型 / 工具</span><span>创建时间 / 耗时</span><span />
      </div>
      {report.data.items.length === 0 && <p className={styles.muted}>没有匹配的运行记录。</p>}
      {report.data.items.map(row => <Fragment key={row.run_id}>
        <button type="button" className={styles.run} aria-expanded={selected === row.run_id}
          onClick={() => select(selected === row.run_id ? "" : row.run_id)}>
          <span><strong>{origins[row.source]}</strong> {row.application_id}
            <small>{row.run_id.slice(0, 8)}</small></span>
          <span className={row.status === "completed" ? styles.good :
            row.status === "failed" ? styles.warn : ""}>{states[row.status] ?? row.status}
            {row.has_unknown && <small>有未知结果</small>}</span>
          <span>{row.target ?? "—"}{row.rejected_attempt_id && <small>已改选</small>}</span>
          <span>模型 {row.attempt_count} · 工具 {row.tool_count}</span>
          <span>{time(row.created_at)}<small>{duration(row.elapsed_ms)}</small></span>
          <span aria-hidden="true">{selected === row.run_id ? "−" : "+"}</span>
        </button>
        {selected === row.run_id && <RunDetails revision={revision} id={row.run_id} />}
      </Fragment>)}
      <Pager offset={offset} more={report.data.has_more} onChange={n => {select(""); setOffset(n);}} />
    </>}
  </>;
}
