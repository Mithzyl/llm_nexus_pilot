import Link from "next/link";
import { MemorySettingsPanel } from "../../../components/settings/MemorySettingsPanel";
import { WorkspaceShell } from "../../../components/workspace/WorkspaceShell";
import { memoryDestination } from "../../../lib/memory-view";
import ui from "../../../components/workspace/workspace.module.css";

/** Resolve the current memory scope before mounting a writable editor. */
export default async function MemoryPage({searchParams}: {
  searchParams: Promise<{project?: string | string[]; entry?: string | string[]}>;
}) {
  const destination = memoryDestination(await searchParams);
  return <WorkspaceShell active="memory">
    {destination ? <MemorySettingsPanel standalone projectId={destination.projectId}
      initialEntry={destination.entry} /> :
      <section className={ui.empty} role="alert"><h2>记忆地址无效</h2>
        <Link className={ui.secondary} href="/settings/memory">返回个人记忆</Link></section>}
  </WorkspaceShell>;
}
