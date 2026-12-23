import type { PersonalMemory } from "./types";
import { applicationName } from "./key-display";

export type MemoryLocation = {
  entry: "native" | "personal_assistant" | "retail";
  projectId?: string;
};

/** Display the actual storage scope when a user consents to saving sensitive information. */
export function memoryScopeName(entry: string, projectId?: string) {
  if (projectId) return "当前项目记忆";
  return entry === "native" ? "个人记忆" : applicationName(entry) + " 托管记忆";
}

/** Resolve a deep link without letting a bad or mixed target fall back to personal writes. */
export function memoryDestination({entry, project}: {
  entry?: string | string[]; project?: string | string[];
}): MemoryLocation | null {
  if (project !== undefined) {
    if (typeof project !== "string" || !/^[a-zA-Z0-9_-]{1,128}$/.test(project)
      || (entry !== undefined && entry !== "native")) return null;
    return { entry: "native", projectId: project };
  }
  if (entry === undefined || entry === "native") return { entry: "native" };
  return entry === "personal_assistant" || entry === "retail" ? { entry } : null;
}

/** Build only local memory destinations; raw search text and memory content remain in state. */
export function memoryPath(entry: string, projectId?: string) {
  const base = "/settings/memory";
  if (projectId) return base + "?project=" + encodeURIComponent(projectId);
  return entry === "native" ? base : base + "?entry=" + encodeURIComponent(entry);
}

/** Filter already-authorized items locally so private search terms never enter request URLs. */
export function filterMemories(items: PersonalMemory[], query: string, status: string, kind: string) {
  const term = query.trim().toLocaleLowerCase();
  return items.filter(item =>
    (!status || item.status === status) && (!kind || (item.memory_type ?? "free_text") === kind)
    && [item.text, ...Object.values(item.typed_data ?? {}), ...item.source?.sources.map(s => s.quote) ?? []]
      .some(value => String(value ?? "").toLocaleLowerCase().includes(term)));
}

const receiptLabels = {
  generated: "已生成建议，未保存",
  candidate: "记忆待确认",
  active: "记忆已保存",
  forgotten: "记忆已忘记",
  superseded: "记忆已有变化",
};

export type MemoryReceipt = {
  id: string;
  scope?: "personal" | "project";
  status: keyof typeof receiptLabels;
  current_status?: PersonalMemory["status"];
  can_undo: boolean;
  entry_id?: string;
  version?: number;
  text?: string;
  sensitive?: boolean;
};

/** Display only server-confirmed states, even if the model claimed success in its prose. */
export function receiptLabel(status: MemoryReceipt["status"], current?: PersonalMemory["status"]) {
  if (status === "superseded" && current) return receiptLabels[current] + " · 版本已更新";
  return receiptLabels[status] ?? "记忆状态待核对";
}
