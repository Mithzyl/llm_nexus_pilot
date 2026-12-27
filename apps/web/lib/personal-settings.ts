import { NexusApiError } from "./api";

/** Apply one Unicode length and byte policy for password recovery and signed-in changes. */
export function validateNewPassword(next: string, confirmation: string) {
  if (Array.from(next).length < 12) {
    return { field: "new_password", message: "新密码至少需要 12 个字符。" };
  }
  if (new TextEncoder().encode(next).length > 1024) {
    return { field: "new_password", message: "新密码过长，请缩短后重试。" };
  }
  if (next !== confirmation) return { field: "confirmation", message: "两次输入的新密码不一致。" };
  return null;
}

/** A signed-in change additionally requires the original password and a different replacement. */
export function validatePasswordChange(current: string, next: string, confirmation: string) {
  if (!current) return { field: "current_password", message: "请输入当前密码。" };
  if (current === next) return { field: "new_password", message: "新密码不能与当前密码相同。" };
  return validateNewPassword(next, confirmation);
}

/** Confirm the new recovery address before sending it to the server for authoritative checks. */
export function validateLoginEmail(current: string, next: string, confirmation: string) {
  if (current.toLowerCase() === next.toLowerCase()) return "新邮箱不能与当前登录邮箱相同。";
  if (next.toLowerCase() !== confirmation.toLowerCase()) return "两次输入的邮箱不一致。";
  return null;
}

/** Distinguish the API's two 401 cases and never render untrusted server or transport details. */
export function passwordChangeError(error: unknown): string {
  if (error instanceof NexusApiError) {
    if (error.status === 401) return error.message === "当前密码不正确。"
      ? "当前密码不正确，请重新输入。" : "登录已失效，请重新登录。";
    if (error.status === 403) return "登录验证失败，请刷新页面后重试。";
    if (error.status === 422) return "请检查当前密码和新密码的长度。";
    if (error.status === 429) return "尝试次数过多，请稍后再试。";
  }
  return "未能确认密码是否修改成功。请先用新密码登录确认。";
}

/** Return a readable account mark without storing any account data. */
export function personalAccountInitial(displayName: string): string {
  const normalized = displayName.trim();
  return normalized ? Array.from(normalized)[0].toUpperCase() : "N";
}

/** Translate product-memory failures without presenting internal codes as UI copy. */
export function memoryErrorMessage(error: unknown): string {
  const message = error instanceof Error ? error.message : "";
  const labels: Record<string, string> = {
    memory_share_target_unavailable: "此应用的托管记忆不可用，请检查账号关联和应用状态。",
    memory_not_allowed: "没有权限访问这个记忆范围。",
    memory_disabled: "记忆已关闭，请先开启后再新增或确认。",
    memory_confirmation_required: "此内容需要你明确确认敏感信息保存。",
    memory_version_conflict: "这条记忆或设置已改变，请刷新后再操作。",
    memory_request_conflict: "此操作的提交标识已使用，请重新确认内容。",
    memory_key_unavailable: "记忆存储尚未配置完成，请联系管理员。",
    memory_storage_unavailable: "记忆暂时无法保存，请重试。",
    memory_content_unavailable: "记忆内容暂时无法读取，请重试。",
    memory_not_found: "这条记忆已不存在或已被忘记。",
    memory_scope_capacity: "当前记忆数量已达到上限，请先整理已有内容。",
    memory_credentials_forbidden: "请不要将密码、密钥或访问令牌保存为记忆。",
  };
  return labels[message] ?? "记忆操作未完成，请刷新确认状态后重试。";
}
