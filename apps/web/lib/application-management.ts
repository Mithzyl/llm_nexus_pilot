import { nexusFetch } from "./api";
import { displayKeyState } from "./key-display";
import type {
  ApplicationKey, ApplicationKeyCreated, ApplicationKeyRequest, ApplicationMember, ApplicationRole,
} from "./types";

type MemberTarget = { user_id: string; expected_version: number };

/** At submission time convert local input to UTC; undefined means invalid, null means unlimited. */
export function applicationExpiry(value: string, now = Date.now()) {
  if (!value) return null;
  const expiry = new Date(value);
  return expiry.getTime() > now ? expiry.toISOString() : undefined;
}

/** A missing role in a legacy response must not unlock any actions. */
export function applicationRoleLabel(role: ApplicationRole) {
  return role === "owner" ? "负责人" : role === "developer" ? "开发者" : "查看者";
}

/** Distinguish two simultaneously active credentials even when their names are identical. */
export function overlappingKey(item: ApplicationKey, keys: ApplicationKey[]) {
  if (displayKeyState(item) !== "可用") return null;
  const partner = keys.find(key => (key.rotated_from_key_id === item.key_id ||
    item.rotated_from_key_id === key.key_id) && displayKeyState(key) === "可用");
  if (!partner) return null;
  return partner.rotated_from_key_id === item.key_id ? "old" : "new";
}

/** All browser management actions are scoped to one registered application. */
function path(application: string) {
  return "me/applications/" + encodeURIComponent(application);
}

/** Only owners may request this application's active membership records. */
export function listAppMembers(app: string, signal?: AbortSignal) {
  return nexusFetch<ApplicationMember[]>(path(app) + "/members", {signal});
}

/** Version zero adds a new grant; changing a member requires the current server version. */
export function grantAppMember(app: string, change: MemberTarget & {role: ApplicationRole}) {
  return nexusFetch<ApplicationMember>(path(app) + "/members", {
    method: "PUT", body: JSON.stringify(change),
  });
}

/** Remove a person's management access without revoking the App's credentials. */
export function removeAppMember(app: string, target: MemberTarget) {
  return nexusFetch<void>(path(app) + "/members/revoke", {
    method: "POST", body: JSON.stringify(target),
  });
}

/** Only the issuing response contains the plaintext; never place it in list state. */
export function issueAppKey(app: string, payload: ApplicationKeyRequest) {
  return nexusFetch<ApplicationKeyCreated>(path(app) + "/keys", {
    method: "POST", body: JSON.stringify(payload),
  });
}

/** Request a replacement with no client-supplied options that could alter the old access. */
export function rotateAppKey(app: string, id: string, requestId: string) {
  return nexusFetch<ApplicationKeyCreated>(path(app) + "/keys/" + encodeURIComponent(id) + "/rotate", {
    method: "POST", body: JSON.stringify({request_id: requestId}),
  });
}

/** Retire one key only after explicit user confirmation. */
export function revokeAppKey(app: string, id: string) {
  return nexusFetch<void>(path(app) + "/keys/" + encodeURIComponent(id), {method: "DELETE"});
}
