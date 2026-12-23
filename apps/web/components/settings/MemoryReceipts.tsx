"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { mutateProductMemory, nexusFetch } from "../../lib/api";
import { receiptLabel, type MemoryReceipt } from "../../lib/memory-view";
import { memoryErrorMessage } from "../../lib/personal-settings";
import styles from "./memory.module.css";

/** Read visible conversation receipts on demand; restoring a page never initiates a write. */
export function MemoryReceipts({runId, projectId}: {runId: string; projectId?: string}) {
  const host = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const [revision, setRevision] = useState(0);
  const [items, setItems] = useState<MemoryReceipt[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const retry = useRef<{signature:string; key:string} | null>(null);

  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) { setVisible(true); observer.disconnect(); }
    });
    if (host.current) observer.observe(host.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!visible) return;
    const controller = new AbortController();
    void nexusFetch<{items:MemoryReceipt[]}>(`runs/${encodeURIComponent(runId)}/memory-changes`, {
      signal:controller.signal,
    }).then(page => {
      if (!controller.signal.aborted) { setItems(page.items); setError(""); }
    }).catch(() => {
      if (!controller.signal.aborted) { setItems([]); setError("记忆状态暂不可用"); }
    });
    return () => controller.abort();
  }, [visible, revision, runId]);

  useEffect(() => {
    /** Recheck the specific displayed revision after edits in the settings dialog. */
    function onChange(event: Event) {
      if (items.some(item => item.entry_id === (event as CustomEvent<string>).detail)) {
        setItems([]);
        setRevision(value => value + 1);
      }
    }
    window.addEventListener("nexus-memory-change", onChange);
    return () => window.removeEventListener("nexus-memory-change", onChange);
  }, [items]);

  /** Confirm a visible ordinary candidate or undo the exact revision, keeping uncertain retries stable. */
  async function decide(item: MemoryReceipt, action: "confirm" | "undo") {
    if (busy || !item.entry_id || !item.version || (item.scope === "project" && !projectId)) return;
    if (action === "undo" && !window.confirm("撤销这次记忆改动？原始对话不会删除。")) return;
    const signature = [action,item.id,item.version].join(":");
    if (retry.current?.signature !== signature) retry.current = {signature,key:crypto.randomUUID()};
    setBusy(true);
    try {
      await mutateProductMemory({
        key:retry.current.key, action, entry_id:item.entry_id, expected_version:item.version,
      }, item.scope === "project" ? projectId : undefined);
      retry.current = null;
    } catch (failure) {
      setError(memoryErrorMessage(failure));
    } finally { setBusy(false); }
  }

  return <div ref={host} aria-live="polite">
    {items.map(item => {
      const project = item.scope === "project";
      const manageable = !project || !!projectId;
      return <div key={item.id} className={styles.receipt}>
        <span>{item.scope && (project ? "项目 · " : "个人 · ")}{receiptLabel(item.status, item.current_status)}
          {item.text && `：${item.text}`}</span>
        {item.status === "candidate" && !item.sensitive && item.text && manageable &&
          <button disabled={busy} onClick={() => void decide(item, "confirm")}>确认记住</button>}
        {item.can_undo && manageable && <button disabled={busy} onClick={() => void decide(item, "undo")}>撤销</button>}
        {item.entry_id && <Link href={project && projectId ? `/settings/memory?project=${encodeURIComponent(projectId)}` : "/settings/memory"}>管理记忆</Link>}
      </div>;
    })}
    {error && <div className={styles.receipt}>{error}<button onClick={() => setRevision(value => value + 1)}>刷新状态</button></div>}
  </div>;
}
