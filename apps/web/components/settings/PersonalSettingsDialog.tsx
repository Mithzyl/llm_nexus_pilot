"use client";

import Link from "next/link";
import { PersonalKeys } from "./PersonalKeys";
import { MemorySettingsPanel } from "./MemorySettingsPanel";
import { UserInstructionSettings } from "./UserInstructionSettings";
import { MCPSettings } from "./MCPSettings";
import { AccountSecurity } from "./AccountSecurity";
import { AccountProfileEditor } from "./AccountProfileEditor";
import {
  useEffect,
  useRef,
  useState,
} from "react";

import { personalAccountInitial } from "../../lib/personal-settings";
import type { WorkspacePrincipal } from "../../lib/types";

type PersonalSettingsSection = "account" | "api-keys" | "memory" | "personalization" | "tools";

type PersonalSettingsDialogProps = {
  principal: WorkspacePrincipal;
  onDisplayNameChanged: (displayName: string) => void;
  projectId?: string;
  onClose: () => void;
  onLogout: () => Promise<void>;
};

const SECTIONS: Array<{
  id: PersonalSettingsSection;
  label: string;
  description: string;
}> = [
  { id: "account", label: "账户", description: "身份与访问方式" },
  { id: "api-keys", label: "API Key", description: "个人调用凭据" },
  { id: "memory", label: "记忆", description: "查看和管理长期记忆" },
  { id: "personalization", label: "个性化提示词", description: "回答风格与指令" },
  { id: "tools", label: "工具连接", description: "批准的 MCP 服务" },
];

/** Limit profile edits to browser accounts and refresh the session list after email changes. */
export function PersonalSettingsDialog({
  principal,
  onDisplayNameChanged,
  projectId,
  onClose,
  onLogout,
}: PersonalSettingsDialogProps) {
  const [section, setSection] = useState<PersonalSettingsSection>("account");
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [emailRevision, setEmailRevision] = useState(0);

  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const dialogRef = useRef<HTMLElement | null>(null);
  const previouslyFocusedElement = useRef<HTMLElement | null>(null);

  useEffect(() => {
    previouslyFocusedElement.current = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
    closeButtonRef.current?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
        return;
      }
      if (event.key !== "Tab" || !dialogRef.current) return;
      const focusableElements = Array.from(dialogRef.current.querySelectorAll<HTMLElement>(
        'a[href], summary, button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      )).filter((element) => !element.hidden && element.getClientRects().length > 0);
      if (focusableElements.length === 0) return;
      const first = focusableElements[0];
      const last = focusableElements.at(-1) as HTMLElement;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      previouslyFocusedElement.current?.focus();
    };
  }, [onClose]);

  /** Delegate logout to the existing authentication flow and keep the dialog locked. */
  async function handleLogout() {
    setIsLoggingOut(true);
    try {
      await onLogout();
    } finally {
      setIsLoggingOut(false);
    }
  }

  const isBrowserSession = principal.authentication_method === "browser_session";
  const accountInitial = personalAccountInitial(principal.display_name);

  return (
    <div className="personal-settings-backdrop" role="presentation" onMouseDown={(event) => {
      if (event.target === event.currentTarget) onClose();
    }}>
      <section
        ref={dialogRef}
        className="personal-settings-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="personal-settings-title"
      >
        <aside className="personal-settings-navigation" aria-label="个人设置栏目">
          <div className="personal-settings-identity">
            <span aria-hidden="true">{accountInitial}</span>
            <div>
              <strong>{principal.display_name}</strong>
              <small>{isBrowserSession ? "已登录账户" : "本机工作区"}</small>
            </div>
          </div>
          <nav>
            {SECTIONS.map((item) => (
              <button
                key={item.id}
                type="button"
                className={section === item.id ? "active" : ""}
                aria-current={section === item.id ? "page" : undefined}
                onClick={() => setSection(item.id)}
              >
                <span>{item.label}</span>
                <small>{item.description}</small>
              </button>
            ))}
          </nav>
          <Link href="/settings/models" className="personal-settings-model-link">
            模型目录 <span aria-hidden="true">↗</span>
          </Link>
        </aside>

        <div className="personal-settings-content">
          <header className="personal-settings-header">
            <div>
              <p className="eyebrow">个人设置</p>
              <h2 id="personal-settings-title">
                {SECTIONS.find((item) => item.id === section)?.label}
              </h2>
            </div>
            <button
              ref={closeButtonRef}
              type="button"
              className="personal-settings-close"
              aria-label="关闭个人设置"
              onClick={onClose}
            >
              ×
            </button>
          </header>

          <div className="personal-settings-body">
            {section === "account" && (
              <section className="settings-section" aria-labelledby="settings-account-heading">
                <div className="settings-section-heading">
                  <div>
                    <p className="eyebrow">访问身份</p>
                    <h3 id="settings-account-heading">你的工作区账户</h3>
                  </div>
                  <span className="settings-status">{isBrowserSession ? "浏览器会话" : "本机模式"}</span>
                </div>
                {isBrowserSession && (
                  <AccountProfileEditor
                    key={`profile:${principal.login_session_id}`}
                    onDisplayNameChanged={onDisplayNameChanged}
                    onEmailChanged={() => setEmailRevision(value => value + 1)}
                  />
                )}
                <dl className="settings-definition-list">
                  {!isBrowserSession && <div><dt>名称</dt><dd>{principal.display_name}</dd></div>}
                  <div><dt>用户标识</dt><dd><code>{principal.user_id}</code></dd></div>
                  <div>
                    <dt>访问方式</dt>
                    <dd>{isBrowserSession ? "登录会话与可撤销 Cookie" : "可信本机单用户访问"}</dd>
                  </div>
                  <div>
                    <dt>可用范围</dt>
                    <dd>{principal.scopes.length ? principal.scopes.join(" · ") : "由后端默认工作区策略决定"}</dd>
                  </div>
                </dl>
                <AccountSecurity key={principal.login_session_id} isBrowserSession={isBrowserSession}
                  emailRevision={emailRevision} />
                {isBrowserSession && (
                  <button
                    type="button"
                    className="settings-danger-action"
                    disabled={isLoggingOut}
                    onClick={() => void handleLogout()}
                  >
                    {isLoggingOut ? "正在退出…" : "退出当前账户"}
                  </button>
                )}
              </section>
            )}

            {section === "api-keys" && (isBrowserSession
              ? <PersonalKeys compact key={principal.user_id} />
              : <p className="settings-lead">当前是本机单用户模式。请启用登录后查看和创建密钥。</p>)}

            {section === "memory" && <MemorySettingsPanel projectId={projectId} />}

            {section === "personalization" && <UserInstructionSettings />}
            {section === "tools" && (isBrowserSession ? <MCPSettings /> : <p>请登录后管理工具连接。</p>)}
          </div>
        </div>
      </section>
    </div>
  );
}
