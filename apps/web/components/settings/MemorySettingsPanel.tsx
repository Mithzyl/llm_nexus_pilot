"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { getMemorySettings, listProductMemories, mutateProductMemory, nexusFetch } from "../../lib/api";
import { memoryErrorMessage } from "../../lib/personal-settings";
import { filterMemories, memoryPath, memoryScopeName, type MemoryLocation } from "../../lib/memory-view";
import { applicationName } from "../../lib/key-display";
import { projectWorkspacePath } from "../../lib/project-workspace";
import { Icon } from "../workspace/Icon";
import { WorkspaceSearch } from "../workspace/WorkspaceShell";
import { MemoryNavigation } from "./MemoryNavigation";
import type { ProjectSummary } from "../../lib/project-workspace";
import styles from "./memory.module.css";
import type { MemoryCommand, MemorySettings, PersonalMemory } from "../../lib/types";
import { MemorySharingEditor } from "./MemorySharingEditor";
import { TypedMemoryFields } from "./TypedMemoryFields";
import { buildTypedMemory, memoryKinds, memoryFields, type MemoryFormKind } from "../../lib/typed-memory-form";

/** Keep the dialog bound to its current project; the full page can select other owned projects. */
export function MemorySettingsPanel({ projectId, standalone = false, initialEntry = "native" }: {
  projectId?: string; standalone?: boolean; initialEntry?: MemoryLocation["entry"];
}) {
  const [scope, setScope] = useState(standalone && projectId ? "project" : "personal");
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [loadingProjects, setLoadingProjects] = useState(true);
  const [projectError, setProjectError] = useState(false);
  const [entry, setEntry] = useState("native");
  useEffect(() => {
    if (!standalone) return;
    const controller = new AbortController();
    /** Request only project names and IDs available to the current workspace account. */
    async function loadOwnedProjects() {
      const items: ProjectSummary[] = [];
      let cursor: string | null = null;
      do {
        const query = new URLSearchParams({limit:"100"});
        if (cursor) query.set("cursor", cursor);
        const page: {items: ProjectSummary[]; next_cursor: string | null} =
          await nexusFetch(`projects?${query}`, {signal: controller.signal});
        items.push(...page.items);
        cursor = page.next_cursor;
      } while (cursor && !controller.signal.aborted);
      if (!controller.signal.aborted) setProjects(items);
    }
    void loadOwnedProjects().catch(() => { if (!controller.signal.aborted) setProjectError(true); })
      .finally(() => { if (!controller.signal.aborted) setLoadingProjects(false); });
    return () => controller.abort();
  }, [standalone]);
  if (standalone) {
    const title = projectId ? projects.find(item => item.project_id === projectId)?.project_name ?? "项目记忆"
      : initialEntry === "native" ? "个人记忆" : applicationName(initialEntry);
    return <div className={styles.workspace}>
      <MemoryNavigation projects={projects} projectId={projectId} entry={initialEntry}
        error={projectError} loading={loadingProjects}/>
      <section className={`settings-memory-panel ${styles.panel} ${styles.standalone}`}
        aria-label="记忆管理" key={memoryPath(initialEntry, projectId)}>
        <MemoryScopeEditor entry={initialEntry} projectId={projectId} title={title} />
      </section>
    </div>;
  }
  const currentProject = scope === "project" ? projectId : undefined;
  const target = currentProject ? "native" : entry;
  return <section className={`settings-section settings-memory-panel ${styles.panel}`} aria-label="记忆管理">
    <div className={styles.scope}>
      <label>记忆范围 <select value={scope} onChange={event => setScope(event.target.value)}>
        <option value="personal">个人记忆</option>
        {projectId && <option value="project">{projects.find(p => p.project_id === projectId)?.project_name ?? "当前项目记忆"}</option>}
      </select></label>
      {!currentProject && <label>来源应用 <select value={entry} onChange={event => setEntry(event.target.value)}>
        <option value="native">Nexus</option><option value="personal_assistant">Assistant · Nexus 托管</option>
        <option value="retail">Retail · Nexus 托管</option>
      </select></label>}
      <Link href={memoryPath(target, currentProject)}>全部记忆 ↗</Link>
    </div>
    {target !== "native" && <p className={styles.hint}>这里只管理 Nexus 托管的记忆，不读取该应用独立保存的内容。</p>}
    <MemoryScopeEditor key={`${target}:${currentProject ?? ""}`} entry={target} projectId={currentProject} />
  </section>;
}

/** Keep one scope's fields and retry identity separate from other scopes and closed dialogs. */
function MemoryScopeEditor({ projectId, entry, title }: { projectId?: string; entry: string; title?: string }) {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [filterKind, setFilterKind] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const formRef = useRef<HTMLTextAreaElement>(null);
  const filtering = !!(query.trim() || status || filterKind);
  const [lastChange, setLastChange] = useState<{entry_id: string; version: number} | null>(null);
  const [history, setHistory] = useState<{id:string; items:{version:number; status:string; text?:string}[]} | null>(null);
  const historyRequest = useRef(0);
  /** Fetch only the selected source's scoped version history, without exposing storage references. */
  async function showHistory(entryId: string) {
    const sequence = ++historyRequest.current;
    try {
      const base = projectId ? `projects/${encodeURIComponent(projectId)}` : "me";
      const value = await nexusFetch<{items:{version:number;status:string;text?:string}[]}>(`${base}/user-memories?entry=${entry}&history_entry_id=${entryId}`);
      if (alive.current && sequence === historyRequest.current) setHistory({id:entryId,items:value.items});
    } catch (failure) {
      if (alive.current && sequence === historyRequest.current) setError(memoryErrorMessage(failure));
    }
  }
  const [settings, setSettings] = useState<MemorySettings | null>(null);
  const [items, setItems] = useState<PersonalMemory[]>([]);
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [text, setText] = useState("");
  const [editing, setEditing] = useState<PersonalMemory | null>(null);
  const [sensitiveConfirmed, setSensitiveConfirmed] = useState(false);
  const [kind, setKind] = useState<MemoryFormKind>("free_text");
  const [fields, setFields] = useState<Record<string,string>>({});
  const [typeConfirmed, setTypeConfirmed] = useState(false);
  const alive = useRef(true);
  const pending = useRef<{ command: string; key: string } | null>(null);
  const filtered = filterMemories(items, query, status, filterKind);
  const targetName = memoryScopeName(entry, projectId);

  useEffect(() => {
    if (formOpen) formRef.current?.focus();
  }, [formOpen, editing]);

  useEffect(() => {
    if (!filtering || nextOffset === null || loading || busy || error) return;
    let current = true;
    void listProductMemories(projectId, nextOffset, entry).then(page => {
      if (!current) return;
      setItems(previous => [...previous, ...page.items]);
      setNextOffset(page.next_offset);
    }).catch(failure => { if (current) setError(memoryErrorMessage(failure)); });
    return () => { current = false; };
  }, [filtering, nextOffset, loading, busy, entry, projectId, error]);

  /** Leave failed writes editable; clear the form only on success or explicit cancellation. */
  function closeEditor() {
    setFormOpen(false); setText(""); setEditing(null); setSensitiveConfirmed(false);
    setKind("free_text"); setFields({}); setTypeConfirmed(false);
  }

  /** Read current settings and a page; failures remain visible rather than becoming empty data. */
  async function refresh(offset = 0) {
    if (!offset) { historyRequest.current++; setHistory(null); }
    try {
      const [state, page] = await Promise.all([getMemorySettings(projectId, entry), listProductMemories(projectId, offset, entry)]);
      if (!alive.current) return;
      setSettings(state);
      setItems(previous => offset === 0 ? page.items : [...previous, ...page.items]);
      setNextOffset(page.next_offset);
      setError("");
    } catch (failure) {
      if (alive.current) setError(memoryErrorMessage(failure));
    } finally {
      if (alive.current) setLoading(false);
    }
  }

  useEffect(() => {
    alive.current = true;
    let cancelled = false;
    void Promise.all([getMemorySettings(projectId, entry), listProductMemories(projectId, 0, entry)]).then(([state, page]) => {
      if (cancelled) return;
      setSettings(state); setItems(page.items); setNextOffset(page.next_offset); setLoading(false);
    }).catch(failure => {
      if (!cancelled) { setError(memoryErrorMessage(failure)); setLoading(false); }
    });
    return () => { cancelled = true; alive.current = false; };
  }, [projectId, entry]);

  /** Retain the same request key on failure; an unknown result must not create a second record. */
  async function execute(command: Omit<MemoryCommand, "key">) {
    if (busy) return;
    const serialized = JSON.stringify(command);
    if (pending.current?.command !== serialized) pending.current = { command: serialized, key: crypto.randomUUID() };
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await mutateProductMemory({ ...command, key: pending.current.key }, projectId, entry) as {entry_id?:string;version?:number;applied_version?:number};
      if (!alive.current) return;
      setLastChange(command.action !== "undo" && result.entry_id && result.applied_version && result.version === result.applied_version ? {entry_id:result.entry_id,version:result.applied_version} : null);
      setHistory(null);
      pending.current = null;
      if (command.action === "correct" || command.action === "save") closeEditor();
      setNotice(command.action === "forget" ? "已忘记；原始对话和文件未删除。" : "操作已保存。");
      await refresh();
    } catch (failure) {
      if (alive.current) setError(memoryErrorMessage(failure));
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  /** Save an explicit form submission with the displayed target/version and separate sensitive consent. */
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!text.trim()) return;
    let typed: Record<string,unknown> | undefined;
    try { typed = buildTypedMemory(kind, fields); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "请检查记忆字段。"); return; }
    if (typed && (!typeConfirmed || !sensitiveConfirmed)) { setError("请确认类型字段和敏感信息保存授权。"); return; }
    void execute({ action: editing ? "correct" : "save", text: text.trim(),
      ...(editing ? { entry_id: editing.entry_id, expected_version: editing.version } : {}),
      ...(typed ? {typed_data:typed, confirmed_type:typeConfirmed} : {}),
      sensitive: editing?.sensitive || sensitiveConfirmed, confirmed_sensitive: sensitiveConfirmed });
  }

  return <>
    {title && <header className={styles.heading}>
      <div>
        <h2>{title}</h2>
        {projectId ? <Link href={projectWorkspacePath(projectId)}>打开项目<Icon name="open" size={14}/></Link>
          : entry === "native" ? <p>对话中可以按需使用的偏好和事实。</p>
          : <p>仅显示 Nexus 托管的记忆，应用自己保存的内容不在这里。</p>}
      </div>
      {!formOpen && <button className={styles.primary} disabled={busy || loading || !settings?.enabled}
        onClick={() => setFormOpen(true)}><Icon name="add" size={17}/>新增记忆</button>}
    </header>}
    {entry === "personal_assistant" && settings && <label><input type="checkbox"
      checked={!!settings.automatic_native_use} disabled={busy || loading}
      onChange={event => { if (event.target.checked && !window.confirm("允许 Nexus 按任务需要使用 Assistant 的有效记忆，包括地址等敏感信息？后续新增和更新也适用，可随时关闭。")) return;
        void execute({action:"automatic_sharing",enabled:event.target.checked,expected_version:settings.version}); }} />允许 Nexus 使用 Assistant 记忆</label>}
    <div className={styles.toolbar}>
      <p data-enabled={settings?.enabled}>{settings ? projectId
        ? settings.mode === "inherit" ? `继承个人设置 · ${settings.enabled ? "已开启" : "已关闭"}` : "项目记忆已关闭"
        : `${entry === "native" ? "个人" : "托管"}记忆${settings.enabled ? "已开启" : "已关闭"}`
        : loading ? "正在读取设置…" : "设置不可用"}</p>
      <button disabled={!settings || loading || busy} onClick={() => settings && void execute({
        action: "settings", enabled: projectId ? settings.mode === "disabled" : !settings.enabled,
        expected_version: settings.version,
      })}>{projectId ? settings?.mode === "disabled" ? "继承入口设置" : "关闭项目记忆"
        : settings?.enabled ? "关闭记忆" : "开启记忆"}</button>
      <button aria-label="刷新记忆" title="刷新记忆" disabled={loading || busy}
        onClick={() => { setLoading(true); void refresh(); }}><Icon name="refresh" size={16}/></button>
      {!title && !formOpen && <button className={styles.primary} disabled={busy || !settings?.enabled}
        onClick={() => setFormOpen(true)}>＋ 新增记忆</button>}
    </div>
    {error && <p role="alert">{error} {entry !== "native" && <Link href="/account-links">查看应用关联</Link>}</p>}
    {notice && <p role="status">{notice}</p>}
    {!settings?.enabled && settings && <p>关闭后不自动使用或新增记忆，仍可查看、纠正和忘记。</p>}
    {formOpen && <form className={`settings-form ${styles.editor}`} onSubmit={submit}>
      <label>记忆类型<select value={kind} disabled={busy} onChange={event => {
        setKind(event.target.value as MemoryFormKind); setFields({}); setTypeConfirmed(false); setSensitiveConfirmed(false);
      }}>{memoryKinds.map(([value,label]) => <option key={value} value={value} disabled={value === "free_text" && Boolean(editing?.typed_data)}>{label}</option>)}</select></label>
      <label>{editing ? "纠正记忆" : "新增记忆"}
        <textarea ref={formRef} aria-label="记忆内容" maxLength={4000} value={text} onChange={event => setText(event.target.value)} />
      </label>
      <TypedMemoryFields kind={kind} values={fields} onChange={value => {setFields(value); setTypeConfirmed(false);}} />
      {kind !== "free_text" && <label><input type="checkbox" checked={typeConfirmed} onChange={event => setTypeConfirmed(event.target.checked)} />
        我已核对以上结构化字段；保存记忆不会创建日历事项或规划路线。
      </label>}
      <label><input type="checkbox" checked={sensitiveConfirmed} onChange={event => setSensitiveConfirmed(event.target.checked)} />
        此条含敏感信息，我确认保存到{targetName}。{entry === "personal_assistant"
          ? "Assistant 可在本人的任务中按需使用。" : "保存不代表授权向外部模型或工具发送。"}
      </label>
      <div className={styles.actions}>
        <button className={styles.primary} disabled={busy || loading || !text.trim() || (!settings?.enabled && !editing)} type="submit">
          {editing ? "保存纠正" : "保存记忆"}
        </button>
        <button type="button" disabled={busy} onClick={closeEditor}>取消编辑</button>
      </div>
    </form>}
    {lastChange && <button disabled={busy} onClick={() => void execute({action:"undo",entry_id:lastChange.entry_id,expected_version:lastChange.version})}>撤销本次改动</button>}
    <div className={styles.filters}>
      <WorkspaceSearch label="搜索记忆或原话" value={query} onChange={setQuery}/>
      <select aria-label="筛选状态" value={status} onChange={event => setStatus(event.target.value)}>
        <option value="">全部状态</option><option value="active">已保存</option><option value="candidate">等待确认</option>
      </select>
      <select aria-label="筛选类型" value={filterKind} onChange={event => setFilterKind(event.target.value)}>
        <option value="">全部类型</option>
        {memoryKinds.map(([value,label]) => <option key={value} value={value}>{label}</option>)}
      </select>
    </div>
    {!loading && !error && filtered.length === 0 && (!filtering || nextOffset === null) &&
      <div className={styles.empty}>
        <Icon name={filtering ? "search" : "memory"} size={26}/>
        <p>{filtering ? "没有符合条件的记忆。" : "暂无记忆。"}</p>
        {filtering && <button onClick={() => {setQuery(""); setStatus(""); setFilterKind("");}}>清除筛选</button>}
      </div>}
    <div className="settings-list">
      {filtered.map(item => <article className={styles.row} key={item.entry_id}>
        <div className={styles.meta}>
          <strong data-state={item.status}>{item.status === "candidate" ? "等待确认"
            : item.status === "forgotten" ? "已忘记" : "已保存"}</strong>
          <span>{memoryKinds.find(([value]) => value === (item.memory_type ?? "free_text"))?.[1]}</span>
          {item.sensitive && <span>敏感</span>}
          {item.source?.text_origin === "model_summary" ? <span>AI 整理</span>
            : item.source?.text_origin === "quotation" ? <span>用户原话</span>
            : item.source_run_id ? <span>来自对话</span> : null}
          <span>版本 {item.version}</span>
          {item.updated_at && <time dateTime={item.updated_at}>{item.updated_at.slice(0,10)}</time>}
        </div>
        <p>{item.text}</p>
        {item.source?.sources.length ? <details>
          <summary>查看原话</summary>
          {item.source.sources.map((source,index) => <blockquote key={index}>{source.quote}</blockquote>)}
        </details> : null}
        {item.typed_data && <dl>{memoryFields[(item.memory_type ?? "free_text") as MemoryFormKind]?.map(field =>
          item.typed_data?.[field.key] != null && <div key={field.key}><dt>{field.label}</dt><dd>{String(item.typed_data[field.key])}</dd></div>)}</dl>}
        <div className={styles.actions}>
          <button disabled={busy} aria-expanded={history?.id === item.entry_id}
            onClick={() => {
              if (history?.id === item.entry_id) { historyRequest.current++; setHistory(null); }
              else void showHistory(item.entry_id);
            }}>
            {history?.id === item.entry_id ? "关闭版本记录" : "版本记录"}</button>
          <button disabled={busy || loading || formOpen} onClick={() => { setFormOpen(true); setEditing(item); setText(item.text ?? ""); setSensitiveConfirmed(false);
            setKind((item.memory_type ?? "free_text") as MemoryFormKind);
            setFields(Object.fromEntries(Object.entries(item.typed_data ?? {}).map(([key,value]) => [key, value == null ? "" : String(value)])));
            setTypeConfirmed(false);
          }}>纠正</button>
          {item.status === "candidate" && <button className={styles.primary} disabled={busy || loading || formOpen || !settings?.enabled} onClick={() => {
            if (item.sensitive && !window.confirm(`确认将这条敏感候选保存到${targetName}？\n${item.text}`)) return;
            void execute({ action: "confirm", entry_id: item.entry_id, expected_version: item.version, confirmed_sensitive: item.sensitive });
          }}>确认记住</button>}
          <button className={styles.forget} disabled={busy || loading || formOpen} onClick={() => {
            if (window.confirm("忘记这条记忆？这不会删除原始对话或文件。")) void execute({ action: "forget", entry_id: item.entry_id, expected_version: item.version });
          }}>忘记</button>
          {!projectId && entry === "native" && item.status === "active" &&
            <MemorySharingEditor key={`${item.entry_id}:${item.version}`} item={item} />}
        </div>
        {history?.id === item.entry_id && <section aria-label="记忆版本" className={styles.history}>
          {history.items.map(value => <p key={value.version}>版本 {value.version} · {
            value.status === "forgotten" ? "已忘记" : `${value.status === "candidate" ? "待确认" : "已保存"} · ${value.text}`
          }</p>)}
        </section>}
      </article>)}
    </div>
    {nextOffset !== null && (filtering ? !error && <p role="status">正在检索其余记忆…</p> :
      <button disabled={loading || busy} onClick={() => { setLoading(true); void refresh(nextOffset); }}>加载更多记忆</button>)}
  </>;
}
