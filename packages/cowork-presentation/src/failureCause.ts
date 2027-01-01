/**
 * Why a tool call failed, in the few words a collapsed row has room for (issue #42).
 *
 * The words are always this client's own. A reason's text is only compared with the runtime's
 * fixed sentences, because a host, a hook or a tool can write anything there. The CLI reads the
 * same sentences (`loopplane.cli.tool_outcome`).
 */

export type FailureKind =
  | "hook"
  | "rule"
  | "policy"
  | "planMode"
  | "network"
  | "limit"
  | "noFolder"
  | "autonomous"
  | "nobody"
  | "unanswered"
  | "reviewer"
  | "earlier"
  | "notAllowed"
  | "outside"
  | "fileNotFound"
  | "fileChanged"
  | "incomplete"
  | "unknownTool"
  | "timeout"
  | "input"
  | "server";

export type FailureCause = FailureKind | { exitCode: number };

export interface FailedCall {
  outcome: "success" | "failure";
  error?: { category?: unknown; reason?: unknown } | null;
  /** What refused the call; a record and an older event do not have it. */
  denied_by?: unknown;
}

/** Read only from a `policy-denial`; a tool name in quotes is written as Python writes it. */
const DENIALS: ReadonlyArray<[RegExp, FailureKind]> = [
  [/^(?:\S+ is denied by a permission rule|tool (['"]).+\1 denied by permission rule)$/, "rule"],
  [/^plan mode is active: (['"]).+\1 is not a read-only tool$/, "planMode"],
  [/^network egress is disabled: tool (['"]).+\1 requires network access$/, "network"],
  [/^(?:subagent|background task|schedule|swarm) (?:depth|fan-out|count|member) cap reached(?: \(\d+\))?; refusing to .+$/, "limit"],
  [/^message cap reached; message not sent$/, "limit"],
  [/^This tool needs a workspace folder bound to the conversation\.$/, "noFolder"],
  [/^\S+ is not available for autonomous use$/, "autonomous"],
  [/^no reviewer available(?: to approve (['"]).+\1)?$/, "nobody"],
  // Written for a reviewer who left and for a stop while the question was open.
  [/^reviewer disconnected$/, "unanswered"],
  [/^not allowed: .+ nobody is there to approve (?:it|this call|this one)$/, "nobody"],
  [/^(?:(['"]).+\1 )?denied by reviewer$/, "reviewer"],
  [/^\S+ was denied earlier in this session$/, "earlier"],
];

/** Read only from a `validation` error, which no external server's own text is given. */
const REJECTIONS: ReadonlyArray<[RegExp, FailureKind]> = [
  [/^path resolves outside the working scope$/, "outside"],
  [/^stale (?:write|edit) rejected: /, "fileChanged"],
  [/^the tool arguments arrived incomplete/, "incomplete"],
];

/** An `execution` error can hold any tool's own text, so the tool has to be the runtime's. */
const FILE_TOOLS: ReadonlySet<string> = new Set(["read_file", "write_file", "edit_file", "notebook_edit"]);
const FILE_NOT_FOUND = /^cannot (?:read|write|edit) [\s\S]+: no such file or directory$/;

const BY_CATEGORY: Readonly<Record<string, FailureKind>> = {
  "policy-denial": "notAllowed",
  "unknown-tool": "unknownTool",
  timeout: "timeout",
  validation: "input",
  "adapter-fault": "server",
};

/** The error's own first line says more than these, so a row that can show it does that instead. */
const GENERAL: ReadonlySet<FailureCause> = new Set<FailureCause>(["fileNotFound", "input", "server"]);

export function isGeneralCause(cause: FailureCause): boolean {
  return GENERAL.has(cause);
}

/** The cause of a failed call, or nothing when there are no words for it. */
export function failureCauseOf(call: FailedCall, toolName: string): FailureCause | undefined {
  if (call.outcome !== "failure" || !call.error) return undefined;
  // A hook's reason is in its own words, so they are not looked at.
  if (call.denied_by === "hook") return "hook";
  const category = typeof call.error.category === "string" ? call.error.category : "";
  const reason = typeof call.error.reason === "string" ? call.error.reason : "";
  if (category === "execution") {
    const code = toolName === "run_command" ? /^command failed with exit code (-?\d{1,10}): /.exec(reason)?.[1] : undefined;
    if (code !== undefined) return { exitCode: Number(code) };
    return FILE_TOOLS.has(toolName) && FILE_NOT_FOUND.test(reason) ? "fileNotFound" : undefined;
  }
  const sentences = category === "policy-denial" ? DENIALS : category === "validation" ? REJECTIONS : [];
  const known = sentences.find(([sentence]) => sentence.test(reason));
  if (known) return known[1];
  if (category === "policy-denial" && call.denied_by === "policy") return "policy";
  return Object.hasOwn(BY_CATEGORY, category) ? BY_CATEGORY[category] : undefined;
}

export function failureWords(cause: FailureCause, t: (key: string) => string): string {
  if (typeof cause === "object") return t("toolRow.failed.exitCode").replace("{code}", String(cause.exitCode));
  return t(`toolRow.failed.${cause}`);
}
