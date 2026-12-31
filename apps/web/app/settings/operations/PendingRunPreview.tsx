import { Fragment, useState } from "react";
import { RunDetails } from "./RunList";
import { type Page, Pager, Pending, pageSize, quantity, time, useReport } from "./reports";
import styles from "./operations.module.css";

const decisions = {
  completed: "完成候选", failed: "失败候选", unknown: "结果未知",
  manual: "待核对", excluded: "已排除",
};
const categories = { operations_summary: "operations_summary", general: "general", other: "其他" };
const reasons: Record<string, string> = {
  generation_completed: "单次生成有完成回执",
  generation_failed: "单次生成失败",
  generation_timeout: "单次生成超时",
  chat_completed: "已保存回答及整轮完成事件",
  chat_failed: "整轮失败，未保存回答",
  unknown_outcome: "调用结果或计费无法确认",
  managed: "已有执行归属或人工交互",
  active_attempt: "模型调用未结束",
  active_tool: "工具执行未结束",
  recent_activity: "近期仍有记录更新",
  no_attempt: "未发现模型调用",
  conflicting_evidence: "状态、时间或事件不一致",
  insufficient_evidence: "无法确认整轮结果",
};
type Decision = keyof typeof decisions;
type Candidate = {
  run_id: string; category: keyof typeof categories; created_at: string;
  decision: Decision; reason: string; session_bound: boolean;
  attempt_count: number; tool_count: number; has_user_message: boolean; has_reply: boolean;
  usage_unknown: boolean; cost_unknown: boolean; terminal_event: string | null;
  last_attempt_ended_at: string | null;
};
type Preview = Page<Candidate> & {
  counts: Record<Decision, number>; observed_at: string; created_before: string;
};

/** Keep observed facts separate from possible corrections. No action mutates a Run. */
export function PendingRunPreview({ revision }: { revision: number }) {
  const [filters, setFilters] = useState({ category: "", decision: "", min_age_hours: "24", run_id: "" });
  const [selected, select] = useState("");
  const [offset, setOffset] = useState(0);
  const params = new URLSearchParams({limit: String(pageSize), offset: String(offset)});
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
  const report = useReport<Preview>("pending-run-preview?" + params, revision);
  const data = report.data;

  /** Start each new evidence set at its first page and close the previous inspector. */
  function filter(change: Partial<typeof filters>) {
    setFilters(previous => ({...previous, ...change}));
    setOffset(0);
    select("");
  }

  return <section aria-label="历史运行修正预览">
    <h2>待处理运行 · 只读预览</h2>
    <p className={styles.muted}>仅检查 PENDING 记录。候选状态须人工核对，不会修改记录或重新执行。</p>
    <form className={styles.filters} onSubmit={event => {
      event.preventDefault();
      filter({ run_id: String(new FormData(event.currentTarget).get("run") ?? "").trim() });
    }}>
      <select aria-label="创建时间" value={filters.min_age_hours}
        onChange={e => filter({min_age_hours:e.target.value})}>
        <option value="1">1 小时前</option>
        <option value="24">24 小时前</option>
        <option value="168">7 天前</option>
        <option value="720">30 天前</option>
      </select>
      <select aria-label="业务分类" value={filters.category}
        onChange={e => filter({category:e.target.value})}>
        <option value="">全部分类</option>
        {Object.entries(categories).map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      </select>
      <input type="search" name="run" maxLength={36} placeholder="完整运行编号" aria-label="运行编号" />
      <button>查询</button>
      {filters.run_id && <button type="reset" onClick={() => filter({run_id:""})}>清除编号</button>}
    </form>
    <div className={styles.decisions} role="group" aria-label="按预览结论筛选">
      <button type="button" aria-pressed={!filters.decision} onClick={() => filter({ decision: "" })}>
        全部 {data && quantity(Object.values(data.counts).reduce((sum, count) => sum + count, 0))}
      </button>
      {(Object.keys(decisions) as Decision[]).map(key =>
        <button type="button" key={key} aria-pressed={filters.decision === key}
          onClick={() => filter({ decision: key })}>
          {decisions[key]} {data && quantity(data.counts[key])}
        </button>)}
    </div>
    {!data ? <Pending report={report} /> : <>
      <p className={styles.muted}>创建时间截至 {time(data.created_before)} · 查询于 {time(data.observed_at)}</p>
      <div className={styles.columns} aria-hidden="true">
        <span>分类 / 运行编号</span><span>预览结论</span><span>判断依据</span>
        <span>模型 / 工具</span><span>创建时间</span><span />
      </div>
      {!data.items.length && <p role="status">没有匹配的待处理记录。</p>}
      {data.items.map(row => <Fragment key={row.run_id}>
        <button type="button" className={styles.run} aria-expanded={selected === row.run_id}
          onClick={() => select(selected === row.run_id ? "" : row.run_id)}>
          <span><strong>{categories[row.category]}</strong><small>{row.run_id.slice(0,8)}</small></span>
          <span className={row.decision === "unknown" ? styles.warn : ""}>{decisions[row.decision]}</span>
          <span>{reasons[row.reason] ?? "需核对执行记录"}</span>
          <span>模型 {row.attempt_count} · 工具 {row.tool_count}</span>
          <span>{time(row.created_at)}</span>
          <span aria-hidden="true">{selected === row.run_id ? "−" : "+"}</span>
        </button>
        {selected === row.run_id && <>
          <div className={styles.detail}>
            <p>当前状态：PENDING · {row.session_bound ? "关联会话" : "无关联会话"} ·
              {row.has_user_message ? " 有用户消息" : " 无用户消息"} ·
              {row.has_reply ? " 有已保存回答" : " 无已保存回答"}</p>
            <p>整轮终止事件：{row.terminal_event ?? "无唯一终止事件"} ·
              末次调用结束：{time(row.last_attempt_ended_at)}</p>
            {row.reason.startsWith("generation_") &&
              <p>只确认了单次调用的结果，请核实调用方是否还有后续步骤。</p>}
            {(row.cost_unknown || row.usage_unknown) &&
              <p className={styles.warn}>用量或费用记录不完整，不代表免费。</p>}
          </div>
          <RunDetails id={row.run_id} revision={revision} />
        </>}
      </Fragment>)}
      <Pager offset={offset} more={data.has_more} onChange={n => {select(""); setOffset(n);}} />
    </>}
  </section>;
}
