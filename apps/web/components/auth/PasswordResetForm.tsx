"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { nexusFetch, NexusApiError } from "../../lib/api";
import { validateNewPassword } from "../../lib/personal-settings";

type PasswordResetFormProps = {
  initialEmail: string;
  onBack: () => void;
  onComplete: (email: string) => void;
};

/** Keep recovery separate from password sign-in. Codes and passwords exist only in this form. */
export function PasswordResetForm({ initialEmail, onBack, onComplete }: PasswordResetFormProps) {
  const [email, setEmail] = useState(initialEmail);
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [seconds, setSeconds] = useState(0);
  const codeInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!seconds) return;
    const timer = window.setTimeout(() => setSeconds(value => Math.max(0, value - 1)), 1000);
    return () => window.clearTimeout(timer);
  }, [seconds]);

  /** Never infer that a mailbox exists or that a particular message was delivered. */
  async function requestCode() {
    if (busy || seconds > 0) return;
    setBusy(true);
    setError("");
    try {
      const result = await nexusFetch<{ message: string }>("auth/password-reset/request", {
        method: "POST", body: JSON.stringify({ email: email.trim() }),
      });
      setSent(true);
      setNotice(result.message);
      setSeconds(60);
      if (codeInput.current) {
        codeInput.current.value = "";
        codeInput.current.focus();
      }
    } catch (failure) {
      setError(failure instanceof NexusApiError ? failure.message : "暂时无法申请重置邮件。");
    } finally {
      setBusy(false);
    }
  }

  /** Submit the proof once; a lost response is not evidence of failure and must not auto-retry. */
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    if (!sent) return requestCode();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const password = String(fields.get("new_password") ?? "");
    const issue = validateNewPassword(password, String(fields.get("confirmation") ?? ""));
    if (issue) {
      setError(issue.message);
      form.querySelector<HTMLInputElement>(`[name="${issue.field}"]`)?.focus();
      return;
    }
    setBusy(true);
    setError("");
    try {
      await nexusFetch("auth/password-reset/verify", {
        method: "POST",
        body: JSON.stringify({
          email: email.trim(), code: String(fields.get("code") ?? "").trim(), new_password: password,
        }),
      });
      form.reset();
      onComplete(email.trim());
    } catch (failure) {
      setError(failure instanceof NexusApiError && failure.status < 500
        ? failure.message : "未确认重置结果，请尝试用新密码登录后再决定是否重新申请。");
    } finally {
      setBusy(false);
    }
  }

  return <form className="authentication-form" method="post" onSubmit={submit}
    aria-busy={busy} onInput={() => setError("")}>
    <p className="authentication-intro">使用登录邮箱接收验证码。密码重置后，所有浏览器都需要重新登录。</p>
    <label>登录邮箱
      <input type="email" autoComplete="username" required maxLength={320} readOnly={busy}
        autoFocus value={email} onChange={event => {
          setEmail(event.target.value);
          setSent(false);
          setSeconds(0);
          setNotice("");
        }} />
    </label>
    {notice && <p role="status">{notice}</p>}
    {sent && <>
      <label>重置验证码
        <input ref={codeInput} name="code" autoComplete="one-time-code" required maxLength={128}
          autoFocus readOnly={busy} placeholder="粘贴邮件中的验证码，15 分钟内有效" />
      </label>
      <label>新密码
        <input name="new_password" type="password" autoComplete="new-password" required
          maxLength={1024} readOnly={busy} placeholder="至少 12 个字符" />
      </label>
      <label>确认新密码
        <input name="confirmation" type="password" autoComplete="new-password" required
          maxLength={1024} readOnly={busy} />
      </label>
    </>}
    {error && <p role="alert" className="authentication-error">{error}</p>}
    <button type="submit" disabled={busy || !email.trim()}>
      {busy ? "正在处理…" : sent ? "重置密码" : "发送验证码"}
    </button>
    <div className="authentication-actions">
      <button type="button" className="auth-text-action" disabled={busy} onClick={onBack}>返回登录</button>
      {sent && <button type="button" className="auth-text-action" disabled={busy || seconds > 0}
        onClick={() => void requestCode()}>{seconds > 0 ? `${seconds} 秒后重发` : "重新发送"}</button>}
    </div>
  </form>;
}
