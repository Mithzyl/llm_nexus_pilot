"use client";

import { useEffect, useState, type FormEvent } from "react";
import { applicationRoleLabel, grantAppMember, listAppMembers, removeAppMember } from "../../lib/application-management";
import { NexusApiError } from "../../lib/api";
import type { ApplicationMember, ApplicationRole } from "../../lib/types";
import ui from "../workspace/workspace.module.css";
import styles from "./application-management.module.css";

const roles: ApplicationRole[] = ["viewer", "developer", "owner"];

/** Manage one App's current grants without providing any cross-account lookup or email search. */
export function ApplicationMembers({ app, userId, enabled, refresh }: {
  app: string; userId: string; enabled: boolean; refresh: () => void;
}) {
  const [members, setMembers] = useState<ApplicationMember[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [user, setUser] = useState("");
  const [role, setRole] = useState<ApplicationRole>("viewer");
  const [editing, setEditing] = useState<ApplicationMember | null>(null);
  const anotherOwner = members?.some(row => row.role === "owner" && row.user_id !== userId && row.is_active);

  useEffect(() => {
    const controller = new AbortController();
    void listAppMembers(app,controller.signal).then(rows => {
      if (!controller.signal.aborted) setMembers(rows);
    }).catch(() => {
      if (!controller.signal.aborted) setError("无法读取成员列表，请刷新应用授权。");
    });
    return () => controller.abort();
  }, [app]);

  /** Keep a pending edit tied to the selected member's version, not just a mutable name. */
  function edit(row: ApplicationMember | null) {
    setEditing(row); setRole(row?.role ?? "viewer"); setUser(row?.user_id ?? "");
    setError(""); setNotice("");
  }

  /** Present the exact target account before changing it; never infer a user from display name. */
  async function save(event: FormEvent) {
    event.preventDefault();
    const id = user.trim();
    if (!id || busy || !members) return;
    if (!editing && members.some(row => row.user_id === id)) {
      setError("该用户已是成员，请使用下方的更改角色。");
      return;
    }
    if (!window.confirm(`确认将 ${id} 设为 ${app} 的${applicationRoleLabel(role)}？`)) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const changed = await grantAppMember(app, {
        user_id: id, role, expected_version: editing?.version ?? 0,
      });
      if (id === userId) { refresh(); return; }
      setMembers([...members.filter(row => row.user_id !== id), changed]);
      edit(null);
      setNotice("成员授权已保存。");
    } catch (failure) { showFailure(failure); }
    finally { setBusy(false); }
  }

  /** Keep the list visible on failure and never imply that a lost response means no change. */
  function showFailure(failure: unknown) {
    const status = failure instanceof NexusApiError ? failure.status : 0;
    setError(status === 409 ? "成员已变化，或必须保留至少一名有效负责人。请刷新授权。"
      : status === 404 ? "未找到可授权的 Nexus 账号，或当前应用不可访问。"
      : status === 403 ? "当前无权执行此操作，请刷新授权。"
      : "操作结果未确认，请先刷新列表核对。");
  }

  /** Remove the person's role, not their Nexus identity, App data or already-issued keys. */
  async function remove(row: ApplicationMember) {
    if (!members || busy ||
        !window.confirm(`移除 ${row.user_id} 对 ${app} 的管理权？已签发密钥仍有效，必要时请另行轮换。`)) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await removeAppMember(app,{user_id:row.user_id,expected_version:row.version});
      if (row.user_id === userId) { refresh(); return; }
      setMembers(members.filter(item => item.user_id !== row.user_id));
      edit(null);
      setNotice("已移除成员。该应用已签发的密钥未撤销。");
    } catch (failure) { showFailure(failure); }
    finally { setBusy(false); }
  }

  return <section aria-label="应用成员" className={styles.members}>
    <h3>应用成员</h3>
    {enabled && members && <form onSubmit={save}>
      <div className={styles.memberForm}>
        <label>Nexus 用户标识
          <input name="member" required value={user} autoComplete="off" maxLength={128}
            placeholder="由对方从个人设置中提供" disabled={busy || !!editing}
            onChange={event => setUser(event.target.value)} />
        </label>
        <label>应用角色
          <select value={role} onChange={event => setRole(event.target.value as ApplicationRole)}
            disabled={busy}>
            {roles.map(value => <option key={value} value={value}>{applicationRoleLabel(value)}</option>)}
          </select>
        </label>
        <button type="submit" disabled={busy || !user.trim() || editing?.role === role}
          className={ui.primary}>{editing ? "保存角色" : "添加成员"}</button>
        {editing && <button type="button" disabled={busy} className={ui.secondary}
          onClick={() => edit(null)}>取消</button>}
      </div>
      <p>{role === "viewer" ? "查看者只能查看密钥掩码、权限和用量。" :
        role === "developer" ? "开发者只能签发和管理本人创建的标准 AI 开发密钥。" :
        "负责人可以管理本应用的成员和全部密钥，不能更改平台批准的额度或模型。"}</p>
    </form>}
    {!members && !error && <p role="status">正在读取成员…</p>}
    {notice && <p role="status">{notice}</p>}
    {error && <div className={styles.error} role="alert">{error}
      <button className={ui.textButton} onClick={refresh}>刷新授权</button></div>}
    <ul>{members?.map(row => {
      const last = row.user_id === userId && !anotherOwner;
      return <li key={row.user_id}>
        <div><strong>{row.display_name}{row.user_id === userId ? "（你）" : ""}</strong>
          <code>{row.user_id}</code></div>
        <span>{applicationRoleLabel(row.role)}{!row.is_active && " · 账号停用"}</span>
        {last ? <span className={styles.caption}>唯一有效负责人</span> :
          <div className={styles.controls}>
            {enabled && row.is_active && <button disabled={busy} className={ui.secondary}
              aria-label={`更改角色：${row.user_id}`} onClick={() => edit(row)}>更改角色</button>}
            <button disabled={busy} className={styles.remove} aria-label={`移除成员：${row.user_id}`}
              onClick={() => void remove(row)}>移除</button>
          </div>}
      </li>;
    })}</ul>
  </section>;
}
