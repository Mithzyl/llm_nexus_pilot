"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  changeLoginEmail, changeNickname, getAccountProfile, NexusApiError, type AccountProfile,
} from "../../lib/api";
import { passwordChangeError, validateLoginEmail } from "../../lib/personal-settings";

type EditField = "nickname" | "email";
type AccountProfileEditorProps = {
  onDisplayNameChanged: (name: string) => void;
  onEmailChanged: () => void;
};

/** Do not echo upstream details or assume a timed-out profile change failed. */
function profileError(error: unknown, field: EditField): string {
  if (error instanceof NexusApiError) {
    if ([401, 403, 429].includes(error.status)) return passwordChangeError(error);
    if (error.status === 409) return "该邮箱不可用或登录信息已变化，请重新核对。";
    if (error.status === 422) return field === "email" ? "请检查新邮箱的格式。" : "请输入有效的昵称。";
  }
  return "未能确认保存结果，请重新打开账户设置核对。";
}

/** Load the private login address only for this panel. Closing the form discards all input. */
export function AccountProfileEditor({ onDisplayNameChanged, onEmailChanged }: AccountProfileEditorProps) {
  const [profile, setProfile] = useState<AccountProfile | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [editing, setEditing] = useState<EditField | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const section = useRef<HTMLElement>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void getAccountProfile(controller.signal).then(result => {
      if (!controller.signal.aborted) setProfile(result);
    }).catch(() => {
      if (!controller.signal.aborted) setError("暂时无法读取账户资料。");
    });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    if (editing) section.current?.scrollIntoView({ block: "start" });
  }, [editing]);

  /** Return keyboard focus to the field's own edit button, also on cancellation. */
  function closeEditor() {
    setEditing(null);
    setError("");
    requestAnimationFrame(() => trigger.current?.focus());
  }

  /** Send only the edited field; the password never leaves the email form except in the POST. */
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!profile || !editing || busy) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const name = String(fields.get("display_name") ?? "").trim();
    const address = String(fields.get("new_email") ?? "").trim();
    const confirmation = String(fields.get("confirm_email") ?? "").trim();
    const issue = editing === "email"
      ? validateLoginEmail(profile.email, address, confirmation)
      : !name ? "昵称不能为空。" : null;
    if (issue) {
      setError(issue);
      return;
    }
    setBusy(true);
    setError("");
    try {
      const updated = editing === "nickname"
        ? await changeNickname(name)
        : await changeLoginEmail(address, confirmation, String(fields.get("current_password") ?? ""));
      form.reset();
      setProfile(updated);
      onDisplayNameChanged(updated.display_name);
      if (editing === "email") onEmailChanged();
      setNotice(editing === "nickname" ? "昵称已保存。" : "登录邮箱已更新，其他浏览器会话已退出。");
      closeEditor();
    } catch (failure) {
      setError(profileError(failure, editing));
      const password = form.querySelector<HTMLInputElement>('[name="current_password"]');
      if (password) {
        password.value = "";
        password.focus();
      }
    } finally {
      setBusy(false);
    }
  }

  if (!profile) return error
    ? <p role="alert">{error} <button type="button" className="profile-action"
      onClick={() => { setError(""); setAttempt(value => value + 1); }}>重试</button></p>
    : <p role="status">正在读取账户资料…</p>;

  return <section ref={section} className="account-profile" aria-label="账户资料">
    {(["nickname", "email"] as const).map(field => {
      const label = field === "nickname" ? "昵称" : "登录邮箱";
      const open = editing === field;
      return <div key={field} className="profile-field">
        <div className="profile-row">
          <div>
            <span>{label}</span>
            <strong>{field === "nickname" ? profile.display_name : profile.email}</strong>
          </div>
          <button type="button" className="profile-action" aria-expanded={open}
            disabled={busy || (editing !== null && !open)}
            aria-label={open ? "取消修改" + label : "修改" + label}
            onClick={event => {
              if (open) return closeEditor();
              trigger.current = event.currentTarget;
              setNotice("");
              setEditing(field);
            }}>{open ? "取消" : "修改"}</button>
        </div>
        {open && <form className="settings-form" aria-label={"修改" + label}
          method="post" onSubmit={submit} aria-busy={busy} onInput={() => setError("")}>
          {field === "nickname"
            ? <label>新昵称
                <input name="display_name" autoComplete="nickname" autoFocus required maxLength={128}
                  defaultValue={profile.display_name} readOnly={busy} />
              </label>
            : <>
                <p>新邮箱将用于登录和找回密码。本次不发验证码，请确认你能收到该地址的邮件。保存后其他浏览器会话将退出。</p>
                <label>新邮箱
                  <input name="new_email" type="email" autoComplete="email" required maxLength={254}
                    readOnly={busy} autoFocus />
                </label>
                <label>确认新邮箱
                  <input name="confirm_email" type="email" autoComplete="off" required maxLength={254}
                    readOnly={busy} />
                </label>
                <label>当前密码
                  <input name="current_password" type="password" autoComplete="current-password"
                    required maxLength={1024} readOnly={busy} />
                </label>
              </>}
          {error && <p role="alert">{error}</p>}
          <div className="settings-form-footer">
            <button type="submit" disabled={busy}>{busy ? "正在保存…" : field === "nickname" ? "保存昵称" : "保存新邮箱"}</button>
          </div>
        </form>}
      </div>;
    })}
    {notice && <p role="status">{notice}</p>}
  </section>;
}
