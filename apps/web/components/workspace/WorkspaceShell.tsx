"use client";

import Link from "next/link";
import { useSyncExternalStore, type ReactNode } from "react";
import { Icon } from "./Icon";
import styles from "./workspace.module.css";

const sections = [
  ["projects", "项目", "/projects"],
  ["memory", "记忆", "/settings/memory"],
  ["apps", "应用", "/account-links"],
  ["keys", "API Key", "/settings/keys"],
] as const;

type Area = (typeof sections)[number][0] | "operations";

/** Listen to local changes and other tabs without storing any user or workspace content. */
function subscribeTheme(listener: () => void) {
  window.addEventListener("storage", listener);
  window.addEventListener("nexus-theme", listener);
  return () => {
    window.removeEventListener("storage", listener);
    window.removeEventListener("nexus-theme", listener);
  };
}

/** Use the same four destinations in the conversation sidebar and full-page workspaces. */
export function WorkspaceLinks({ active }: { active?: Area }) {
  return <nav aria-label="工作台导航" className={active ? styles.navigation : styles.shortcuts}>
    {sections.map(([id, label, href]) => <Link
      key={id} href={href} prefetch={false} aria-current={id === active ? "page" : undefined}
    >
      <Icon name={id} size={17} />
      {id === "projects" && !active ? "项目与文件" : label}
    </Link>)}
  </nav>;
}

/** Keep top navigation fixed while each area controls its own list and detail scroll regions. */
export function WorkspaceShell({ active, children }: { active: Area; children: ReactNode }) {
  const dark = useSyncExternalStore(subscribeTheme,
    () => localStorage.getItem("nexuspilot-theme") === "dark", () => false);

  /** Persist the same theme preference as the existing conversation page. */
  function toggleTheme() {
    localStorage.setItem("nexuspilot-theme", dark ? "light" : "dark");
    window.dispatchEvent(new Event("nexus-theme"));
  }

  return <main className={`${styles.frame} workspace-shell ${dark ? "theme-dark" : ""}`}>
    <header className={styles.bar}>
      <Link className={styles.brand} href="/" aria-label="返回 NexusPilot 对话工作台">
        <span className="brand-mark" aria-hidden="true" />NexusPilot
      </Link>
      <WorkspaceLinks active={active} />
      <div className={styles.barActions}>
        <button type="button" className={styles.iconButton} onClick={toggleTheme}
          aria-label={dark ? "切换到浅色主题" : "切换到深色主题"}>
          <Icon name={dark ? "sun" : "moon"} />
        </button>
        <Link href="/" className={styles.chatLink}><Icon name="chat" size={16} />返回对话</Link>
      </div>
    </header>
    <div className={styles.surface}>{children}</div>
  </main>;
}

/** Present a single local filter with an explicit clear action and an accessible name. */
export function WorkspaceSearch({ label, value, onChange }: {
  label: string; value: string; onChange: (text: string) => void;
}) {
  return <div className={styles.search}>
    <Icon name="search" size={17} />
    <input aria-label={label} placeholder={label} type="search" value={value}
      onChange={event => onChange(event.target.value)} />
    {value && <button type="button" aria-label={`清除${label}`} onClick={() => onChange("")}>
      <Icon name="close" size={15} />
    </button>}
  </div>;
}
