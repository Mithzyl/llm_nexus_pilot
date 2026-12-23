import type { PersonalApiKey, PersonalApiKeyCreated } from "./types";

/** Explicitly retain only displayable fields, including when a creation response has extra data. */
export function withoutPlaintext(created: PersonalApiKeyCreated): PersonalApiKey {
  const {api_key_id, name, masked_key, scopes, created_at, expires_at, last_used_at, revoked_at} = created;
  return {api_key_id, name, masked_key, scopes, created_at, expires_at, last_used_at, revoked_at};
}

/** Preserve terminal key states but never call a disabled application's other keys available. */
export function displayKeyState(
  key: Pick<PersonalApiKey, "revoked_at" | "expires_at">, now = Date.now(), inactive = false,
) {
  if (key.revoked_at) return "已撤销";
  if (key.expires_at && Date.parse(key.expires_at) <= now) return "已过期";
  return inactive ? "应用停用" : "可用";
}

/** Use a Chinese local date without replacing missing dates with the current time. */
export function localDate(value: string | null | undefined, fallback = "—", includeTime = false) {
  if (!value || !Number.isFinite(Date.parse(value))) return fallback;
  return new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "medium", ...(includeTime ? {timeStyle: "short"} : {}),
  }).format(new Date(value));
}

/** Keep known App names consistent; unknown apps are shown by their actual identifier. */
export function applicationName(id: string) {
  if (id === "personal_assistant") return "Personal Assistant";
  if (id === "retail") return "Retail";
  return id;
}
