/**
 * Traditional Chinese wording of the reasons the runtime writes for a refused or
 * failed tool step (spec 096 FR-005, FR-006; research R2).
 *
 * The runtime's English sentences are not changed: the window owns the
 * translation. Each matcher is an exact sentence or an anchored pattern with
 * named captures; a captured path, tool name or number is put into the Chinese
 * sentence as it came. A reason no matcher accepts is shown as written, and in
 * the English window every reason is shown as written, except one a matcher
 * rewords with `en`: the window says "folder", never "workspace" (#32), and
 * never calls the person a reviewer who disconnected (#33).
 *
 * The sentences are pinned to the runtime by
 * `__tests__/fixtures/runtime-reasons.json`, which
 * `tests/contract/test_desktop_reason_fixture.py` checks against the runtime's
 * own constants and functions.
 */

export interface ReasonMatcher {
  /** Names the fixture sample of this matcher. */
  id: string;
  /** The exact sentence, or a pattern anchored at both ends. */
  match: string | RegExp;
  /** Traditional Chinese sentence; `{name}` takes the capture of that name. */
  zh: string;
  /** The English window's sentence, when it is not the runtime's as written. */
  en?: string;
}

// A path is whatever the model wrote, so a capture takes anything up to the fixed tail.
export const REASON_MATCHERS: readonly ReasonMatcher[] = [
  {
    id: "outside-folder",
    match: "path resolves outside the working scope",
    zh: "路徑超出已綁定資料夾的範圍。",
  },
  {
    id: "no-folder",
    match: "This tool needs a workspace folder bound to the conversation.",
    zh: "這個工具需要先替對話綁定一個資料夾。",
    // The runtime says "workspace folder"; the window says "folder" (#32).
    en: "This tool needs a folder bound to the conversation.",
  },
  // A refusal arrives without the tool name (the approval boundary) or with it in quotes, as
  // Python writes a repr (the workspace rules). The tool name is already on the row, so the
  // Chinese sentence leaves it out.
  { id: "refused-by-person", match: "denied by reviewer", zh: "你已拒絕這個操作。" },
  {
    id: "refused-by-person-named",
    match: /^'(?<tool>[^']+)' denied by reviewer$/,
    zh: "你已拒絕這個操作。",
  },
  {
    id: "cancelled-waiting",
    match: "reviewer disconnected",
    zh: "等待你回應時已取消。",
    // The person at the window is the runtime's "reviewer", and nothing disconnected (#33).
    en: "Cancelled while waiting for your answer.",
  },
  // A tool the run's cancel stopped while it ran, or kept from starting (#68).
  { id: "cancelled-running", match: "cancelled before the tool finished", zh: "工具完成前已取消。" },
  {
    id: "tool-unavailable-autonomous",
    match: /^(?<tool>\S+) is not available for autonomous use$/,
    zh: "{tool} 不能由助理自行使用。",
  },
  {
    id: "tool-unavailable-unknown",
    match: /^unknown tool: (?<name>[\s\S]+)$/,
    zh: "沒有這個工具：{name}。",
  },
  {
    id: "file-not-found-read",
    match: /^cannot read (?<path>[\s\S]+): no such file or directory$/,
    zh: "無法讀取 {path}：找不到這個檔案或資料夾。",
  },
  {
    id: "file-not-found-write",
    match: /^cannot write (?<path>[\s\S]+): no such file or directory$/,
    zh: "無法寫入 {path}：找不到這個檔案或資料夾。",
  },
  {
    id: "file-not-found-edit",
    match: /^cannot edit (?<path>[\s\S]+): no such file or directory$/,
    zh: "無法編輯 {path}：找不到這個檔案或資料夾。",
  },
  {
    id: "not-text",
    match: "This file is not text (not valid UTF-8), so it was not read.",
    zh: "這個檔案不是文字檔（不是有效的 UTF-8），所以沒有讀取。",
  },
  {
    id: "changed-since-read-write",
    match: /^stale write rejected: (?<path>[\s\S]+) changed since it was last read in this session$/,
    zh: "沒有寫入 {path}：它在這次對話讀取之後已被更動。",
  },
  {
    id: "changed-since-read-edit",
    match: /^stale edit rejected: (?<path>[\s\S]+) changed since it was last read in this session$/,
    zh: "沒有編輯 {path}：它在這次對話讀取之後已被更動。",
  },
  {
    id: "time-limit",
    // The gateway writes its limit as a float ("60.0s"), so keep the digits as they came.
    match: /^(?<tool>\S+) exceeded its (?<seconds>\d+(?:\.\d+)?)s execution time limit$/,
    zh: "{tool} 超過 {seconds} 秒的執行時間限制。",
  },
  {
    id: "repaired",
    match: "interrupted before completion; repaired on resume",
    zh: "這個步驟在完成前被中斷，重新開啟對話時已修復。",
  },
  {
    id: "no-person-questions",
    match: "no user is available to answer questions",
    zh: "目前沒有人可以回答問題。",
  },
  { id: "no-person-reviewer", match: "no reviewer available", zh: "目前沒有人可以核准。" },
  {
    id: "no-person-reviewer-named",
    match: /^no reviewer available to approve '(?<tool>[^']+)'$/,
    zh: "目前沒有人可以核准。",
  },
  // A refusal nobody at the window made (#23): the session's memory of an earlier "deny", a
  // permission rule (the approval boundary writes the tool first, the workspace rules quote it),
  // a failing approval handler, and the two decide-stage policies.
  {
    id: "denied-earlier",
    match: /^(?<tool>\S+) was denied earlier in this session$/,
    zh: "{tool} 在這次對話稍早已被拒絕。",
  },
  {
    id: "denied-by-permission-rule",
    match: /^(?<tool>\S+) is denied by a permission rule$/,
    zh: "{tool} 被權限規則拒絕。",
  },
  {
    id: "denied-by-rule-named",
    match: /^tool '(?<tool>[^']+)' denied by permission rule$/,
    zh: "{tool} 被權限規則拒絕。",
  },
  {
    id: "approval-handler-raised",
    match: "approval handler raised",
    zh: "核准流程發生錯誤，已拒絕這個操作。",
  },
  {
    id: "capability-not-read-only",
    match: /^capability policy: tool '(?<tool>[^']+)' is not read-only$/,
    zh: "能力政策只允許唯讀工具，{tool} 不是唯讀工具。",
  },
  {
    id: "capability-not-concurrency-safe",
    match: /^capability policy: tool '(?<tool>[^']+)' is not concurrency-safe$/,
    zh: "能力政策只允許可並行的工具，{tool} 不可並行。",
  },
  {
    id: "network-disabled",
    match: /^network egress is disabled: tool '(?<tool>[^']+)' requires network access$/,
    zh: "網路連線已關閉，{tool} 需要連線所以無法執行。",
  },
  {
    id: "question-unanswered",
    match: "the question was not answered (no user attached or cancelled)",
    zh: "這個問題沒有得到回答（沒有使用者在線，或已取消）。",
  },
];

/** The matcher that accepts this reason, if any. */
function findMatcher(reason: string): { matcher: ReasonMatcher; groups: Record<string, string> } | undefined {
  for (const matcher of REASON_MATCHERS) {
    if (typeof matcher.match === "string") {
      if (reason === matcher.match) return { matcher, groups: {} };
      continue;
    }
    const groups = matcher.match.exec(reason)?.groups;
    if (groups) return { matcher, groups };
  }
  return undefined;
}

/** The id of the matcher that accepts this reason: what the runtime's sentence means, in the window's terms. */
export function reasonId(reason: string): string | undefined {
  return findMatcher(reason)?.matcher.id;
}

/** The reason as the window shows it: translated in Traditional Chinese when known, else as written. */
export function translateReason(reason: string, locale: string): string {
  const found = findMatcher(reason);
  if (locale !== "zh-TW") return found?.matcher.en ?? reason;
  if (!found) return reason;
  const { matcher, groups } = found;
  // A function replacer, so a `$&` in a file name is text and not a replacement pattern.
  return matcher.zh.replace(/\{(\w+)\}/g, (placeholder, name: string) => groups[name] ?? placeholder);
}
