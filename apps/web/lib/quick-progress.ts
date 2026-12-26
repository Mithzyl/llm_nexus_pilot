/** Only user-facing text is projected from the Worker's complete ordered turn log. */
export type QuickProgressPage = {
  run_id: string;
  response_execution_id: string;
  status: string;
  tool_call_count: number;
  items: {sequence: number; attempt_id: string | null; text_delta: string | null; tool_boundary?: boolean}[];
  through_sequence: number;
  has_more: boolean;
};

export type QuickDraft = {
  executionId: string;
  attemptId: string | null;
  sequence: number;
  text: string;
  status: string;
  toolCount: number;
};

/** Consume a contiguous page atomically. A new attempt replaces the text preceding a tool call. */
export function appendQuickProgress(runId: string, previous: QuickDraft | undefined, page: QuickProgressPage): QuickDraft {
  if (page.run_id !== runId || !page.response_execution_id ||
      (previous && previous.executionId !== page.response_execution_id)) {
    throw new Error("快速回复的执行标识不一致。");
  }
  let sequence = previous?.sequence ?? 0;
  let attemptId = previous?.attemptId ?? null;
  let text = previous?.text ?? "";
  for (const item of page.items) {
    if (item.sequence <= sequence) continue;
    if (item.sequence !== sequence + 1) throw new Error("快速回复事件不连续。");
    if (item.attempt_id && item.attempt_id !== attemptId) {
      attemptId = item.attempt_id;
      text = "";
    }
    text = item.tool_boundary ? "" : text + (item.text_delta ?? "");
    sequence = item.sequence;
  }
  if (page.through_sequence !== sequence || (page.has_more && sequence === (previous?.sequence ?? 0))) {
    throw new Error("快速回复进度游标未正确推进。");
  }
  const active = ["queued", "running", "waiting_for_input"].includes(page.status);
  return {executionId: page.response_execution_id, attemptId, sequence, text: active ? text : "",
    status: page.status, toolCount: page.tool_call_count};
}

/** Drain already committed pages without sleeping between them; this never initiates generation. */
export async function readQuickProgress(
  runId: string, previous: QuickDraft | undefined, load: (cursor: number) => Promise<QuickProgressPage>,
): Promise<QuickDraft> {
  let draft = previous;
  while (true) {
    const page = await load(draft?.sequence ?? 0);
    draft = appendQuickProgress(runId, draft, page);
    if (!page.has_more) return draft;
  }
}
