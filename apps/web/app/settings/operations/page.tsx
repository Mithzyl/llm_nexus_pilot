"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { WorkspaceShell } from "../../../components/workspace/WorkspaceShell";
import { Applications, Pools } from "./Resources";
import { PendingRunPreview } from "./PendingRunPreview";
import { RunList } from "./RunList";
import { Pending, quantity, time, useReport } from "./reports";
import styles from "./operations.module.css";

type Overview = {
  observed_at: string; environment: string; backend: string; worker_count: number;
  worker_last_seen: string | null; worker_window_seconds: number; default_pool: string | null;
  queued: number; running: number; active_calls: number; unknown_calls: number;
  expired_standard: number; expired_standalone: number;
};
const sections = { runs: "调用记录", preview: "历史预览", pools: "模型池", apps: "应用与额度" };

/** Show database samples, not a promise of provider or Worker availability. */
function OverviewStrip({ revision }: { revision: number }) {
  const report = useReport<Overview>("overview", revision);
  const data = report.data;
  if (!data) return <Pending report={report} />;
  return <>
    <div className={styles.observation}>
      <span className={styles.good}>API 已响应</span>
      <span>{data.environment} · {time(data.observed_at)}</span>
      <span>默认池：{data.default_pool ?? "未指定"}</span>
    </div>
    <dl className={styles.metrics}>
      <div><dt>独立 Worker</dt><dd>{data.backend !== "worker" ? "内联模式" :
        data.worker_count ? data.worker_count + " 在线" : "未观测到"}</dd></div>
      <div><dt>等待领取</dt><dd>{quantity(data.queued)}</dd></div>
      <div><dt>运行中</dt><dd>{quantity(data.running)}</dd></div>
      <div><dt>在途模型调用</dt><dd>{quantity(data.active_calls)}</dd></div>
      <div><dt>结果未知 · 累计</dt><dd className={data.unknown_calls ? styles.warn : ""}>
        {quantity(data.unknown_calls)}</dd></div>
    </dl>
    <p className={styles.muted}>最近心跳：{time(data.worker_last_seen)}（{data.worker_window_seconds} 秒内计为在线）
      {data.expired_standard > 0 && <span className={styles.warn}> · {data.expired_standard} 个标准请求待收尾</span>}
      {data.expired_standalone > 0 && <span className={styles.warn}> · {data.expired_standalone} 个独立生成待收尾</span>}
    </p>
  </>;
}

/** Render the private operations workspace; every underlying read is independently authorized. */
export default function OperationsPage() {
  const [section, setSection] = useState<keyof typeof sections>("runs");
  const [revision, setRevision] = useState(0);
  const access = useReport<{ allowed: boolean }>("access", revision);
  useEffect(() => {
    /** Recheck browser identity after a page restored from the browser's history cache. */
    function restored(event: PageTransitionEvent) {
      if (event.persisted) setRevision(n => n + 1);
    }
    window.addEventListener("pageshow", restored);
    return () => window.removeEventListener("pageshow", restored);
  }, []);
  return <WorkspaceShell active="operations">
    <div className={styles.root}>
      <div className={styles.heading}>
        <div><Link href="/settings/models">模型目录</Link><h1>平台运行管理</h1></div>
        <button onClick={() => setRevision(n => n + 1)}>刷新数据</button>
      </div>
      {!access.data ? <Pending report={access} /> : !access.data.allowed ?
        <p role="alert">当前账号没有平台运行管理权限。</p> :
        <>
          <OverviewStrip revision={revision} />
          <nav className={styles.tabs} aria-label="运行管理分区">
            {(Object.keys(sections) as (keyof typeof sections)[]).map(key =>
              <button key={key} aria-pressed={section === key} onClick={() => setSection(key)}>
                {sections[key]}</button>)}
          </nav>
          {section === "runs" ? <RunList revision={revision} /> :
            section === "preview" ? <PendingRunPreview revision={revision} /> :
            section === "pools" ? <Pools revision={revision} /> : <Applications revision={revision} />}
        </>}
    </div>
  </WorkspaceShell>;
}
