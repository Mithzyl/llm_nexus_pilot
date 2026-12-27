"use client";

import { useEffect, useState } from "react";

import { loginWithPassword, nexusFetch } from "../../lib/api";
import { RegistrationForm } from "./RegistrationForm";
import { PasswordResetForm } from "./PasswordResetForm";
import type { WorkspacePrincipal } from "../../lib/types";

type AuthenticationGateProps = {
  isChecking: boolean;
  unavailableMessage?: string | null;
  onAuthenticated: (principal: WorkspacePrincipal) => void;
};

/** Keep sign-in password-only and show enrollment and recovery independently when enabled. */
export function AuthenticationGate({
  isChecking,
  unavailableMessage,
  onAuthenticated,
}: AuthenticationGateProps) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [registrationEnabled, setRegistrationEnabled] = useState(false);
  const [registering, setRegistering] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [resetEnabled, setResetEnabled] = useState(false);
  const [registrationNotice, setRegistrationNotice] = useState("");
  useEffect(() => {
    let active = true;
    void nexusFetch<{enabled: boolean}>("auth/registration").then(result => {
      if (active) setRegistrationEnabled(result.enabled === true);
    }).catch(() => { if (active) setRegistrationEnabled(false); });
    void nexusFetch<{enabled:boolean}>("auth/password-reset").then(result=>{
      if(active) setResetEnabled(result.enabled === true);
    }).catch(()=>{if(active) setResetEnabled(false);});
    return () => {active = false;};
  }, []);

  /** Submit local credentials and hand the committed browser principal to the workspace. */
  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSubmitting || !email.trim() || !password) return;
    setIsSubmitting(true);
    setErrorMessage(null);
    try {
      const principal = await loginWithPassword({
        email: email.trim(),
        password,
        device_name: "Web browser",
      });
      setPassword("");
      onAuthenticated(principal);
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "登录失败，请稍后重试。");
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <main className="authentication-page">
      <section className="authentication-panel" aria-labelledby="authentication-title">
        <div className="authentication-brand">
          <div className="brand-mark" aria-hidden="true"><span /></div>
          <span>NexusPilot</span>
        </div>
        {isChecking ? (
          <div className="authentication-checking" role="status">
            <span />
            正在连接工作台…
          </div>
        ) : unavailableMessage ? (
          <>
            <h1 id="authentication-title">工作台暂不可用</h1>
            <p className="authentication-error" role="alert">{unavailableMessage}</p>
            <button type="button" onClick={() => window.location.reload()}>重试</button>
          </>
        ) : (
          <>
            <p className="eyebrow">受保护的对话工作台</p>
            <h1 id="authentication-title">{resetting ? "找回密码" : registering ? "注册" : "登录"}</h1>
            {registrationNotice && <p className="authentication-notice" role="status">{registrationNotice}</p>}
            {resetting ? <PasswordResetForm initialEmail={email} onBack={() => setResetting(false)}
              onComplete={address => {
                setResetting(false);
                setEmail(address);
                setPassword("");
                setRegistrationNotice("密码已重置，原登录会话已退出，请使用新密码登录。");
              }} /> : registering ? <RegistrationForm onBack={() => setRegistering(false)} onComplete={() => {
              setRegistering(false); setRegistrationNotice("注册成功，请使用新账号登录。");
            }} /> : <>
            <p className="authentication-intro">使用你的账号继续。</p>
            <form className="authentication-form" onSubmit={handleSubmit}>
              <label>
                <span>邮箱</span>
                <input
                  type="email"
                  name="email"
                  autoComplete="username"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  required
                  maxLength={320}
                />
              </label>
              <label>
                <span>密码</span>
                <input
                  type="password"
                  name="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  required
                  maxLength={1_024}
                />
              </label>
              {errorMessage && <p className="authentication-error" role="alert">{errorMessage}</p>}
              <button type="submit" disabled={isSubmitting || !email.trim() || !password}>
                {isSubmitting ? "正在登录…" : "登录"}
              </button>
            </form>
            <div className="authentication-actions">
              {resetEnabled && <button type="button" className="auth-text-action" disabled={isSubmitting}
                onClick={() => {
                  setPassword(""); setErrorMessage(null); setResetting(true); setRegistrationNotice("");
                }}>忘记密码</button>}
              {registrationEnabled && <button type="button" className="auth-text-action" disabled={isSubmitting}
                onClick={() => {
                  setPassword(""); setErrorMessage(null); setRegistering(true); setRegistrationNotice("");
                }}>注册账号</button>}
            </div>
            </>}
          </>
        )}
      </section>
    </main>
  );
}
