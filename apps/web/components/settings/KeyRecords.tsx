"use client";

import { useState, type ReactNode } from "react";
import { displayKeyState, localDate } from "../../lib/key-display";
import type { PersonalApiKey, ApplicationKey } from "../../lib/types";
import { Icon } from "../workspace/Icon";
import { WorkspaceSearch } from "../workspace/WorkspaceShell";
import ui from "../workspace/workspace.module.css";
import styles from "./keys.module.css";

type RecordItem = PersonalApiKey | ApplicationKey;

/** Keep the displayed identity separate from the secret and from the longer internal key ID. */
function shortMask(key: RecordItem) {
  const [prefix, suffix] = key.masked_key.split("…");
  return suffix ? prefix.slice(0, 12) + "…" + suffix : key.masked_key;
}

/** Render masked records and optional rollout labels; never use the full key for display. */
export function KeyRecords<T extends RecordItem>({ items, action, annotation, more, inactive = false, compact = false }: {
  items: T[];
  action?: (item: T) => ReactNode;
  annotation?: (item: T) => ReactNode;
  more?: ReactNode;
  inactive?: boolean;
  compact?: boolean;
}) {
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("");
  const filtered = items.filter(item =>
    (!filter || displayKeyState(item, undefined, inactive) === filter) &&
    [item.name, item.masked_key].some(value => value.toLowerCase().includes(search.trim().toLowerCase()))
  );
  return <div className={compact ? styles.compact : styles.records}>
    {(!compact || items.length > 4 || search || filter) && <div className={styles.filter}>
      <WorkspaceSearch label="搜索名称或密钥掩码" value={search} onChange={setSearch} />
      <select aria-label="密钥状态" value={filter} onChange={event => setFilter(event.target.value)}>
        <option value="">全部状态</option>
        {[inactive ? "应用停用" : "可用", "已过期", "已撤销"].map(label => <option key={label}>{label}</option>)}
      </select>
    </div>}
    {filtered.length > 0 ?
      <>
        <div className={styles.labels} aria-hidden="true">
          <span>名称与掩码</span><span>权限</span><span>最近使用</span><span>密钥状态</span>
        </div>
        {filtered.map(item => {
          const id = "api_key_id" in item ? item.api_key_id : item.key_id;
          const state = displayKeyState(item, undefined, inactive);
          return <details className={styles.record} key={id}>
            <summary>
              <span className={styles.name}>
                <Icon name="keys" size={19} />
                <span><strong>{item.name}</strong><code>{shortMask(item)}</code>{annotation?.(item)}</span>
              </span>
              <span className={styles.permissions}>{item.scopes.map(scope => scope === "execute" ? "执行" : "读取").join("、")}</span>
              <span className={styles.last}>{localDate(item.last_used_at, "尚未使用")}</span>
              <span className={styles.state} data-active={!inactive && state === "可用"}>{state}</span>
              <Icon name="down" size={16}/>
            </summary>
            <div className={styles.detail}>
              <dl>
                <div><dt>密钥掩码</dt><dd><code>{item.masked_key}</code></dd></div>
                <div><dt>权限</dt><dd>{item.scopes.join(" · ")}</dd></div>
                {"interfaces" in item && <div><dt>调用入口</dt><dd>{item.interfaces.map(name =>
                  name === "standard" ? "标准 AI" : "深度接入").join("、")}</dd></div>}
                <div><dt>创建时间</dt><dd>{localDate(item.created_at, "—", true)}</dd></div>
                <div><dt>最近使用</dt><dd>{localDate(item.last_used_at, "尚未使用", true)}</dd></div>
                <div><dt>到期时间</dt><dd>{localDate(item.expires_at, "长期有效", true)}</dd></div>
                {item.revoked_at && <div><dt>撤销时间</dt><dd>{localDate(item.revoked_at, "—", true)}</dd></div>}
              </dl>
              {action?.(item)}
            </div>
          </details>;
        })}
      </> :
      <div className={styles.noRows}>
        {items.length ? <>当前列表无匹配项。<button className={ui.textButton} onClick={() => {
          setFilter(""); setSearch("");
        }}>清除筛选</button></> : "暂无密钥记录"}
      </div>}
    {more}
  </div>;
}
