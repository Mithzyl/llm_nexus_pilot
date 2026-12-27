"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { changeCurrentPassword } from "../../lib/api";
import { passwordChangeError, validatePasswordChange } from "../../lib/personal-settings";
import { LoginSessions } from "./LoginSessions";

/** Keep passwords in the mounted form only; refresh sessions after password or email changes. */
export function AccountSecurity({ isBrowserSession, emailRevision = 0 }: {
  isBrowserSession: boolean;
  emailRevision?: number;
}) {
  const [editing, setEditing] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [sessionRevision, setSessionRevision] = useState(0);
  const toggle = useRef<HTMLButtonElement>(null);
  const passwordSection = useRef<HTMLElement>(null);

  // Focusing the first field alone can leave the confirmation and save button below the fold.
  useEffect(() => {
    if (editing) passwordSection.current?.scrollIntoView({ block: "start" });
  }, [editing]);

  if (!isBrowserSession) {
    return <div className="settings-note">
      <strong>本机模式限制</strong>
      <p>本机模式不签发个人 API Key，也不提供浏览器会话管理；需要时请启用后端登录。</p>
    </div>;
  }

  /** Submit once, preserving literal password characters and leaving the active cookie intact. */
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const current = String(fields.get("current_password") ?? "");
    const next = String(fields.get("new_password") ?? "");
    const issue = validatePasswordChange(current, next, String(fields.get("confirmation") ?? ""));
    if (issue) {
      setError(issue.message);
      form.querySelector<HTMLInputElement>(`[name="${issue.field}"]`)?.focus();
      return;
    }
    setPending(true);
    setError("");
    try {
      await changeCurrentPassword(current, next);
      form.reset();
      setEditing(false);
      setNotice("密码已修改。当前浏览器保持登录，其他登录会话已退出。");
      setSessionRevision(value => value + 1);
      requestAnimationFrame(() => toggle.current?.focus());
    } catch (failure) {
      setError(passwordChangeError(failure));
      const input = form.querySelector<HTMLInputElement>('[name="current_password"]');
      if (input) {
        input.value = "";
        input.focus();
      }
    } finally {
      setPending(false);
    }
  }

  return <>
    <section className="account-password" ref={passwordSection} aria-labelledby="account-password-title">
      <div className="account-password-heading">
        <h4 id="account-password-title">登录密码</h4>
        <button ref={toggle} type="button" disabled={pending} aria-expanded={editing}
          onClick={() => { setError(""); setNotice(""); setEditing(!editing); }}>
          {editing ? "取消" : "修改密码"}
        </button>
      </div>
      {notice ? <p role="status">{notice}</p> : <p>修改后，当前浏览器保持登录，其他登录会话将退出。</p>}
      {editing && (
        <form className="settings-form" aria-label="修改登录密码" method="post" onSubmit={submit}
          aria-busy={pending} onInput={() => setError("")}>
          <label>当前密码
            <input name="current_password" type="password" autoComplete="current-password"
              required maxLength={1024} readOnly={pending} autoFocus />
          </label>
          <label>新密码
            <input name="new_password" type="password" autoComplete="new-password"
              placeholder="至少 12 个字符" required maxLength={1024} readOnly={pending} />
          </label>
          <label>确认新密码
            <input name="confirmation" type="password" autoComplete="new-password"
              required maxLength={1024} readOnly={pending} />
          </label>
          {error && <p role="alert">{error}</p>}
          <div className="settings-form-footer">
            <button type="submit" disabled={pending}>{pending ? "正在保存…" : "保存新密码"}</button>
          </div>
        </form>
      )}
    </section>
    <Link href="/account-links">管理应用账号关联</Link>
    <LoginSessions key={`${emailRevision}:${sessionRevision}`} />
  </>;
}
