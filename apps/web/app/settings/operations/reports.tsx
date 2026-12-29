import { useEffect, useState } from "react";
import { NexusApiError, nexusFetch } from "../../../lib/api";
import styles from "./operations.module.css";

export const prefix = "me/operations";
export const pageSize = 12;
export type Page<T> = { items: T[]; has_more: boolean };
export type Report<T> = { data?: T; error?: string; key: string };

/** Keep only the access flag during revalidation, so mounted filters survive a data refresh.
 * Every data panel clears the old records, and the server authorizes each new request.
 */
export function useReport<T>(path: string, revision: number): Report<T> {
  const key = path + "#" + revision;
  const [result, setResult] = useState<Report<T>>({ key: "" });
  useEffect(() => {
    const controller = new AbortController();
    void nexusFetch<T>(prefix + "/" + path, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setResult({ key, data }); })
      .catch(error => {
        if (controller.signal.aborted) return;
        const status = error instanceof NexusApiError ? error.status : 0;
        setResult({ key, error: status === 401 ? "登录已过期，请返回工作台登录。" :
          status === 403 ? "当前账号没有平台运行管理权限。" : "读取失败，请刷新重试。" });
      });
    return () => controller.abort();
  }, [key, path]);
  return result.key === key || (path === "access" && result.data) ? result : { key };
}

/** Keep connection or authorization failures distinct from an empty report. */
export function Pending({ report }: { report: Report<unknown> }) {
  return report.error ? <p role="alert">{report.error}</p> :
    <p role="status" className={styles.muted}>正在读取…</p>;
}

/** Navigate without implying an overall total from the first page. */
export function Pager({ offset, more, onChange, size = pageSize }: {
  offset: number; more: boolean; onChange: (n: number) => void; size?: number;
}) {
  if (!offset && !more) return null;
  return <div className={styles.pager}>
    <button disabled={!offset} onClick={() => onChange(offset - size)}>上一页</button>
    <span>第 {offset / size + 1} 页</span>
    <button disabled={!more} onClick={() => onChange(offset + size)}>下一页</button>
  </div>;
}

/** Format an observation in the operator's timezone, never substitute the current time. */
export function time(iso: string | null) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
    hour12: false,
  });
}

/** Keep unknown tokens and time distinct from confirmed zeroes. */
export function quantity(n: number | null) {
  return n == null ? "待确认" : n.toLocaleString("zh-CN");
}

const reasons: Record<string, string> = {
  at_capacity: "并发已满", cooldown: "冷却中", recovery_in_progress: "正在恢复",
  disabled: "已停用", not_granted: "应用未获授权", egress_denied: "供应商未获准",
  outside_retry_scope: "不在改选范围", rate_limited: "上游限流", timeout: "超时",
  provider_unavailable: "供应商不可用", provider_outcome_unknown: "上游结果未知",
  network_error: "连接异常", authentication_error: "上游认证失败",
  reasoning_effort_unsupported: "不支持所选思考等级", tools_unsupported: "不支持工具",
  streaming_unsupported: "不支持流式", context_window_too_small: "上下文不足",
  before_dispatch: "派发前中断", after_attempt: "调用已结束，返回前中断",
  outcome_unknown: "执行中断，上游结果未知",
};

/** Preserve unfamiliar server codes rather than translating them into a guessed cause. */
export function reason(value: string) {
  return reasons[value] ?? value;
}
