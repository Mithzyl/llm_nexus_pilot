"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { memoryPath } from "../../lib/memory-view";
import type { ProjectSummary } from "../../lib/project-workspace";
import { Icon } from "../workspace/Icon";
import styles from "./memory.module.css";

/** Render the same destinations as a rail or a compact selector according to viewport width. */
export function MemoryNavigation({ projects, projectId, entry, error, loading }: {
  projects: ProjectSummary[]; projectId?: string; entry: string; error: boolean; loading: boolean;
}) {
  const router = useRouter();
  const selected = memoryPath(entry, projectId);
  const groups = [
    { label: "工作台", items: [{name:"个人记忆", path: memoryPath("native"), icon:"person" as const}] },
    { label: "项目", items: projects.map(project => ({ name:project.project_name,
      path:memoryPath("native",project.project_id), icon:"projects" as const })) },
    { label: "应用 · Nexus 托管", items: [
      {name:"Personal Assistant", path:memoryPath("personal_assistant"), icon:"apps" as const},
      {name:"Retail", path:memoryPath("retail"), icon:"apps" as const},
    ] },
  ];
  return <aside className={styles.rail} aria-label="记忆范围">
    <div className={styles.railTitle}><h1>记忆</h1></div>
    <nav aria-label="选择记忆范围">
      {groups.map(group => <section key={group.label}>
        <h2>{group.label}</h2>
        {group.items.map(item => <Link key={item.path} href={item.path} prefetch={false}
          title={item.name} aria-current={selected === item.path ? "page" : undefined}>
          <Icon name={item.icon} size={17}/><span>{item.name}</span>
        </Link>)}
        {group.label === "项目" && !projects.length && !error && (loading ?
          <p role="status">正在读取项目…</p> : <Link href="/projects">创建项目<Icon name="open" size={14}/></Link>)}
      </section>)}
    </nav>
    <label>记忆范围
      <select value={selected} onChange={event => router.push(event.target.value)}>
        {projectId && !projects.some(item => item.project_id === projectId) &&
          <option value={selected}>当前项目记忆</option>}
        {groups.map(group => <optgroup key={group.label} label={group.label}>
          {group.items.map(item => <option key={item.path} value={item.path}>{item.name}</option>)}
        </optgroup>)}
      </select>
    </label>
    {error && <p role="alert">项目列表暂时不可用。</p>}
  </aside>;
}
