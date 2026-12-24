/**
 * One vocabulary for the states a person has to act on.
 *
 * The runtime's own names for these — `acceptEdits`, `read_only`, "not owner" —
 * are precise and say nothing about consequence. A control surface that prints
 * them is asking the reader to already know the implementation. These map each
 * state to what it means for the next thing the agent does, without softening
 * it: someone deciding whether to approve a tool call needs the consequence, not
 * reassurance.
 *
 * Each function returns a translation *key*, not a sentence, so the same
 * vocabulary reaches a reader in their own language. The English text lives in
 * the shared provider's fallback messages, so a host that supplies no messages
 * at all still gets readable English.
 */

import type { PresentationAgentControls } from "./models";

const PERMISSION_POSTURE: Record<string, string> = {
  plan: "posture.plan",
  acceptEdits: "posture.acceptEdits",
  dontAsk: "posture.dontAsk",
  bypassPermissions: "posture.bypassPermissions",
};

/** The default when no mode is selected: every tool call is offered for review. */
export const ASKS_FIRST_POSTURE = "posture.asksFirst";

/**
 * How much the agent may do without asking, for the run that is happening or
 * the one that would happen next. Returns null when the host cannot say, so a
 * caller shows nothing rather than guessing a posture.
 */
export function permissionPostureLabel(
  controls: PresentationAgentControls | null | undefined,
): string | null {
  if (!controls || controls.unavailable) return null;
  const run = controls.activeRun ?? controls.lastAcceptedRun ?? null;
  if (run?.planActive) return PERMISSION_POSTURE.plan!;
  const mode = run?.mode ?? controls.defaultMode;
  if (!mode) return ASKS_FIRST_POSTURE;
  // An unrecognized mode returns its own id, not the cautious default. If a
  // future mode is more permissive than "asks first" and this table has not
  // caught up, showing the safe phrase would be a false reassurance in exactly
  // the place a reader is deciding how much to trust the agent. An unknown key
  // falls through the lookup unchanged, so the id is what appears.
  return PERMISSION_POSTURE[mode] ?? mode;
}

/**
 * What allowing a tool actually does, for the built-in tools.
 *
 * "Approve tool run_command?" is not a decidable question for someone who does
 * not already know what `run_command` is, and this is the one dialog where
 * getting the wording wrong has consequences. So: state the effect, do not
 * soften it, and return null for anything not listed rather than guessing —
 * a confident sentence about an unknown tool is worse than no sentence.
 */
const TOOL_CONSEQUENCE: Record<string, string> = {
  write_file: "tool.write_file",
  edit_file: "tool.edit_file",
  notebook_edit: "tool.notebook_edit",
  undo_file: "tool.undo_file",
  run_command: "tool.run_command",
  web_fetch: "tool.web_fetch",
  web_search: "tool.web_search",
  spawn_subagent: "tool.spawn_subagent",
  memory_write: "tool.memory_write",
  message_send: "tool.message_send",
  swarm_dispatch: "tool.swarm_dispatch",
  schedule_create: "tool.schedule_create",
  schedule_cancel: "tool.schedule_cancel",
  task_create: "tool.task_create",
  task_stop: "tool.task_stop",
  read_file: "tool.read_file",
  glob_files: "tool.glob_files",
  search_files: "tool.search_files",
  grep: "tool.grep",
};

export function toolConsequence(toolName: string): string | null {
  return TOOL_CONSEQUENCE[toolName] ?? null;
}

/**
 * What a pane can do right now.
 *
 * `mode` is `interactive` or `read_only` and `leaseOwner` says whether this pane
 * holds the single interactive lease. Printed raw — "Mode: read_only", "Lease:
 * not owner" — that is two rows of implementation naming a reader has to
 * assemble into one fact with no hint that it is recoverable.
 */
export function paneStateLabel(
  mode: string | null | undefined,
  leaseOwner: boolean | null | undefined,
): string {
  if (leaseOwner) return "pane.driving";
  if (mode === "read_only") return "pane.readOnly";
  if (mode === "interactive") return "pane.interactive";
  return mode || "pane.unknown";
}

/** Why a pane is read-only, when the host knows another pane is holding it. */
export function paneReadOnlyReason(
  leaseOwner: boolean | null | undefined,
  otherPaneHoldsLease: boolean | null | undefined,
): string | null {
  if (leaseOwner) return null;
  return otherPaneHoldsLease ? "pane.otherRunning" : "pane.noneRunning";
}

/**
 * Why a run ended, as a translation key. The codes are the runtime's closed
 * `TerminationReason` set. An unrecognized code returns itself, not a guess:
 * the lookup passes an unknown key through unchanged, so the raw code is what
 * appears — a new reason is shown honestly rather than mislabelled.
 */
const TERMINATION_REASON: Record<string, string> = {
  "natural-completion": "terminated.reason.natural-completion",
  "turn-budget-exhausted": "terminated.reason.turn-budget-exhausted",
  cancelled: "terminated.reason.cancelled",
  "unrecoverable-error": "terminated.reason.unrecoverable-error",
  "budget-exceeded": "terminated.reason.budget-exceeded",
};

export function terminationReasonLabel(reason: string): string {
  return TERMINATION_REASON[reason] ?? reason;
}

/** English for every key above; hosts merge their own locales over this. */
export const VOCABULARY_EN: Record<string, string> = {
  "posture.asksFirst": "Asks before acting",
  "posture.plan": "Planning only — no changes",
  "posture.acceptEdits": "Edits files without asking",
  "posture.dontAsk": "Runs allowed tools without asking",
  "posture.bypassPermissions": "Approvals bypassed",

  "pane.driving": "Driving this conversation",
  "pane.readOnly": "Read-only",
  "pane.interactive": "Interactive",
  "pane.unknown": "Unknown",
  "pane.otherRunning": "Another pane is running.",
  "pane.noneRunning": "No pane is running yet.",
  "pane.takeOver": "Take over",
  "pane.readOnlyBanner": "This pane is read-only.",

  "inspection.heading": "Inspection",
  "inspection.unavailable": "Inspection unavailable.",
  "inspection.cost": "Cost",
  "inspection.context": "Context",
  "inspection.uploads": "Uploads",
  "inspection.artifacts": "Artifacts",
  "value.unavailable": "Unavailable",
  "value.unknown": "Unknown",
  "value.unpriced": "Unpriced",

  "approval.label": "Approval request",
  "approval.question": "Let LoopPlane use",
  "approval.questionEnd": "?",
  "approval.input": "What it will be given",
  "toolInput.omitted": "… {count} more characters not shown",
  "approval.allow": "Allow",
  "approval.deny": "Deny",
  "approval.alwaysAllow": "Allow for this conversation",
  "approval.file": "File",
  "approval.change": "+{added} −{removed} lines",
  "approval.changeLabel": "Change",
  "dock.announce": "{label}: {text}",
  "dialog.stopRun": "Stop run",
  "tool.write_file": "This creates or overwrites a file in your folder.",
  "tool.edit_file": "This changes a file in your folder.",
  "tool.notebook_edit": "This changes a notebook in your folder.",
  "tool.undo_file": "This restores a file to how it was before an earlier edit.",
  "tool.run_command": "This runs a command on this computer.",
  "tool.web_fetch": "This downloads a page from the internet.",
  "tool.web_search": "This sends your query to a search provider on the internet.",
  "tool.spawn_subagent": "This starts a second agent run.",
  "tool.memory_write": "This saves a note the agent will see in later conversations.",
  "tool.message_send": "This sends a message to another agent.",
  "tool.swarm_dispatch": "This hands work to another agent.",
  "tool.schedule_create": "This schedules work to run later, without asking again.",
  "tool.schedule_cancel": "This cancels scheduled work.",
  "tool.task_create": "This starts work that keeps running in the background.",
  "tool.task_stop": "This stops background work.",
  "tool.read_file": "This reads a file in your folder.",
  "tool.glob_files": "This lists files in your folder.",
  "tool.search_files": "This searches your folder for a file.",
  "tool.grep": "This searches the contents of files in your folder.",

  "action.fork": "Fork",
  "action.copy": "Copy",
  "action.copied": "Copied",
  "action.regenerate": "Regenerate",
  "action.copyCode": "Copy code",
  "conversation.label": "Conversation",
  "message.you": "You message",
  "message.files": "Attached files",
  "message.assistant": "LoopPlane message",
  "jump.latest": "Jump to latest",
  "reasoning.label": "Thinking",
  "reasoning.details": "Reasoning details",

  "toolRow.state.running": "running",
  "toolRow.state.success": "success",
  "toolRow.state.failure": "failure",
  "toolRow.state.denied": "Denied by you",
  "toolRow.state.outOfScope": "Outside the folder",
  "toolRow.answered": "You answered: {answer}",
  "toolRow.input": "Input",
  "toolRow.result": "Result",
  "toolRow.noResult": "No output",
  "toolRow.details": "{name} tool details",
  "toolRow.reference": "Artifact reference",
  "toolRow.attachReference": "Attach reference",

  "question.label": "Question",
  "question.send": "Send",
  "question.answer": "Your answer",
  "question.answerPlaceholder": "Type your answer",
  "question.hintMany": "Choose one or more",
  "question.hintOne": "Choose one",


  // Status words the host projects as enums; each key is `status.<value>`.
  "status.priced": "priced",
  "status.partially_unpriced": "partially priced",
  "status.unpriced": "unpriced",
  "status.available": "available",
  "status.unavailable": "unavailable",
  "status.enabled": "enabled",
  "status.disabled": "disabled",
  "status.within": "within",
  "status.near": "near",
  "status.exceeded": "exceeded",
  "status.unknown": "unknown",
  "status.fallback": "fallback",
  "status.host-default": "host-default",
  "status.allow": "allow",
  "status.ask": "ask",
  "status.deny": "deny",

  "common.cancel": "Cancel",
  "confirm.deleteBody": "“{name}” will be deleted and cannot be restored.",
  "settings.editingUnavailable": "Editing is unavailable on this server, so changes cannot be saved.",
  "settings.model.pickToSave": "Choose a model to save it as the default.",

  "inspection.tab.skills": "Skills",
  "inspection.tab.tools": "Tools",
  "inspection.tab.mcp": "MCP",
  "inspectionStatus.available": "Available",
  "inspectionStatus.read_only": "Read only",
  "inspectionStatus.priced": "Priced",
  "inspectionStatus.unpriced": "Unpriced",
  "inspectionStatus.partially_unpriced": "Partially unpriced",
  "inspectionStatus.unavailable": "Unavailable",
  "inspectionStatus.unknown": "Unknown",
  "inspectionFoot.model": "Model",
  "inspectionFoot.cost": "Cost this conversation",
  "inspectionFoot.context": "Context used",
  "inspectionFoot.approvalMode": "Approval mode",
  "inspectionFoot.folder": "Folder",
  "inspectionFoot.tools": "Tools",
  "inspectionFoot.uploads": "Uploads",
  "inspectionFoot.artifacts": "Artifacts",
  "inspectionFoot.schedules": "Schedules",
  "inspectionFoot.monthly": "Month-to-date spend",
  "inspectionFoot.toolsAvailable": "{n} available",
  "inspectionFoot.money": "${amount}",
  "inspectionFoot.unavailable.one": "{n} item unavailable",
  "inspectionFoot.unavailable.other": "{n} items unavailable",
  "shell.openSessions": "Open conversations",
  "shell.closePane": "Close {title}",

  "rail.label": "Main navigation",
  "rail.newConversation": "New conversation",
  "rail.conversations": "Conversations",
  "rail.settings": "Settings",
  "rail.logOut": "Log out",
  "navigation.label": "Conversations",
  "navigation.close": "Close conversations",
  "activity.label": "Activity",
  "activity.hint": "Tool calls, approvals and their results appear here in order, with the time each one takes.",
  "activity.elapsed": "elapsed {time}",
  "activity.entryElapsed": "elapsed {time}",
  "activity.limit": "limit {time}",
  "activity.unit.ms": "ms",
  "activity.unit.s": "s",
  "activity.target.in": "in",
  "activity.noTools": "This run used no tools.",
  "activity.timeline": "Tool calls",
  "activity.waiting": "waiting for approval",
  "activity.interrupted": "Interrupted",
  "activity.cancelled": "Cancelled",
  "activity.noResult": "No result yet",
  "activity.files": "Files touched",
  "activity.file.read": "read",
  "activity.file.changed": "changed",
  "activity.file.waiting": "waiting for approval",
  "activity.result.done": "Done",
  "activity.result.none": "No matches",
  "activity.result.matches.one": "1 match in 1 file",
  "activity.result.matches.inOne": "{n} matches in 1 file",
  "activity.result.matches.other": "{n} matches in {files} files",
  "activity.result.lines.one": "1 line",
  "activity.result.lines.other": "{n} lines",
  "activity.result.files.one": "1 file",
  "activity.result.files.other": "{n} files",
  "activity.result.wrote": "Wrote {n} characters",
  "activity.result.edited": "Edited",
  "transcript.usedTools.one": "used 1 tool",
  "transcript.usedTools.other": "used {n} tools",
  "message.file.picture": "Picture ({type})",
  "message.file.unnamed": "Attached file",
  "past.readOnly": "This is an earlier conversation. For now you can only read it. To go on, start a new chat.",
  "past.newChat": "Start a new chat",
  "past.tools": "Tools used in this conversation",
  "past.noTools": "No tools were used in this conversation.",
  "past.failed": "This conversation could not be read just now",
  "past.failed.hint": "The network or the server may have a problem. The conversation is still in the list.",
  "past.retry": "Try again",
  "past.empty": "Nothing was said in this conversation",
  "past.empty.hint": "It was opened, but no message was ever sent.",
  "past.not-stored": "The content of this conversation was not kept",
  "past.not-stored.hint": "This server does not store conversations.",
  "past.ending.stopped.reply": "Stopped: the reply above is not complete.",
  "past.ending.stopped.noReply": "Stopped: no reply was written.",
  "past.ending.failed.reply": "Failed: an error ended this run, so the reply above is not complete.",
  "past.ending.failed.noReply": "Failed: an error ended this run before a reply was written.",
  "past.ending.limited.reply": "Stopped at a limit: the reply above may not be complete.",
  "past.ending.limited.noReply": "Stopped at a limit: no reply was written.",
  "past.ending.cut-off.reply": "Did not finish: this run was cut off, so the reply above is not complete.",
  "past.ending.cut-off.noReply": "Did not finish: this run was cut off before a reply was written.",
  "past.ending.not-over.reply": "Not over yet: this run was still going when this was read.",
  "past.ending.not-over.noReply": "Not over yet: this run was still going when this was read.",
  "composer.stop": "Stop",
  "conversations.today": "Today",
  "conversations.yesterday": "Yesterday",
  "conversations.earlier": "Earlier",
  "conversations.search": "Search conversations",
  "conversations.empty": "No conversations yet",
  "conversations.noMatches": "No conversations match",
  "runState.idle": "Ready",
  "runState.streaming": "Replying…",
  "runState.tool": "Running a tool",
  "runState.approval": "Waiting for your approval",
  "runState.completed": "Completed",
  "runState.stopped": "Stopped by you",
  "runState.failed": "Failed",
  "runState.limited": "Stopped at a limit",
  "audit.label": "Turn audit",
  "audit.loading": "Loading turn audit…",
  "audit.unavailable": "Turn audit unavailable.",
  "audit.empty": "No audit entries.",
  "audit.state.completed": "completed",
  "audit.state.interrupted": "interrupted",
  "audit.reason.natural-completion": "natural-completion",
  "audit.reason.turn-budget-exhausted": "turn-budget-exhausted",
  "audit.reason.cancelled": "cancelled",
  "audit.reason.unrecoverable-error": "unrecoverable-error",
  "audit.reason.budget-exceeded": "budget-exceeded",
  "audit.turnOrdinal": "Turn {n}",
  "audit.checkpoint": "Checkpoint {n}",
  "capabilities.label": "Capability status",
  "capabilities.unavailable": "Capability status unavailable.",

  "terminated.turn.one": "{n} turn",
  "terminated.turn.other": "{n} turns",
  "terminated.reason.natural-completion": "completed",
  "terminated.reason.turn-budget-exhausted": "turn limit reached",
  "terminated.reason.cancelled": "cancelled",
  "terminated.reason.unrecoverable-error": "stopped after an error",
  "terminated.reason.budget-exceeded": "budget exceeded",
  "terminated.reason.stoppedByUser": "stopped by you",
  "terminated.failed.title": "Stopped because of an error",
  "terminated.failed.detail": "The reply was not completed.",
  "terminated.failed.retry": "Retry",
  "runEnding.stopped.byUser": "The partial reply is kept. Tools that were running were cancelled.",
  "runEnding.stopped.other": "The partial reply is kept. Tools that were running were cancelled.",
  "runEnding.failed": "The run stopped because of an error, so the reply is incomplete. Check your connection and the model provider, then retry.",
  "runEnding.limited.turns": "The run used all the turns it was allowed. Send a follow-up to carry on, or start a new conversation.",
  "runEnding.limited.budget": "The run reached its spending limit. Raise the limit, then send a follow-up, or start a new conversation.",
  "runEnding.cause.auth-rejected": "The model provider rejected the API key. Check the key and its permissions, then retry.",
  "runEnding.cause.model-not-found": "The model provider does not know this model. Choose another model or check its name, then retry.",
  "runEnding.cause.rate-limited": "The model provider is receiving too many requests. Wait a moment, then retry.",
  "runEnding.cause.provider-unavailable": "The model provider is busy or has a problem. Wait a moment, then retry.",
  "runEnding.cause.connection-failed": "The model provider could not be reached. Check your network connection, then retry.",
  "runEnding.cause.billing": "The model provider account has no credit or quota left. Check its billing, then retry.",
  "runEnding.cause.context-too-long": "The conversation is too long for this model. Start a new conversation.",
  "runEnding.cause.output-limit": "The reply was cut off at the output limit. Send a follow-up to carry on.",
  "runEnding.cause.declined": "The model declined to answer. Try rephrasing your request.",
  "runEnding.cause.prompt-blocked": "A rule set up for this app blocked the message, so the model did not see it.",
  "runEnding.followUp": "Write a follow-up",
  "notices.title": "Notices",
  "notices.price.title": "Spending limit not applied",
  "notices.price.detail": "This model has no price set, so its cost cannot be counted. This does not stop the run.",
  "notices.ledger.title": "Monthly limit not applied",
  "notices.ledger.detail": "Earlier usage could not be read. This does not stop the run.",
  "notices.input-rejected.title": "Message not sent",
  "notices.input-rejected.detail": "Another run was still going. Wait for it to end, then send it again.",
  "notices.reply-ignored.title": "Your answer was not used",
  "notices.reply-ignored.detail": "The request had already been settled or was no longer open.",
  "notices.record-lost.title": "Part of the earlier conversation is missing",
  "notices.record-lost.detail": "A saved record could not be read and was skipped.",
  "notices.call-repaired.title": "A tool was interrupted last time",
  "notices.call-repaired.detail": "It never reported a result, so it is recorded as interrupted.",
  "notices.compacted.title": "Earlier messages were shortened",
  "notices.compacted.detail": "The conversation was getting long, so its oldest part is now kept as a summary. This does not stop the run.",
  "notices.blocked.title": "A rule blocked the message",
  "notices.rule-skipped.title": "A rule was skipped",
  "notices.rule-skipped.detail": "A rule set up for this app failed, so it was not applied.",
  "notices.unknown.title": "The app reported a problem",
  "runEnding.reason": "Reason: {reason}",
  "empty.hint": "Ask a question, or tell me what you want done.",
};

/**
 * Traditional Chinese for every key in VOCABULARY_EN. A host's own zh-TW map
 * still wins; this is the layer beneath it, so a host that never copied these
 * keys does not show the English to a Chinese reader.
 */
export const VOCABULARY_ZH_TW: Record<string, string> = {
  "posture.asksFirst": "行動前先詢問",
  "posture.plan": "僅規劃，不做變更",
  "posture.acceptEdits": "不經詢問直接編輯檔案",
  "posture.dontAsk": "不經詢問直接執行已允許的工具",
  "posture.bypassPermissions": "已略過核可",

  "pane.driving": "正在操作此對話",
  "pane.readOnly": "唯讀",
  "pane.interactive": "可互動",
  "pane.unknown": "未知",
  "pane.otherRunning": "另一個窗格正在執行。",
  "pane.noneRunning": "目前沒有窗格在執行。",
  "pane.takeOver": "接手",
  "pane.readOnlyBanner": "此窗格為唯讀。",

  "inspection.heading": "檢視",
  "inspection.unavailable": "無法檢視。",
  "inspection.cost": "成本",
  "inspection.context": "情境",
  "inspection.uploads": "上傳",
  "inspection.artifacts": "成品",
  "value.unavailable": "無法使用",
  "value.unknown": "未知",
  "value.unpriced": "未計價",

  "approval.label": "核可要求",
  "approval.question": "要讓 LoopPlane 使用",
  "approval.questionEnd": "嗎？",
  "approval.input": "它將收到的內容",
  "toolInput.omitted": "… 另有 {count} 個字元未顯示",
  "approval.allow": "允許一次",
  "approval.deny": "拒絕",
  "approval.alwaysAllow": "這個對話都允許",
  "approval.file": "檔案",
  "approval.change": "+{added} −{removed} 行",
  "approval.changeLabel": "變更",
  "dock.announce": "{label}：{text}",
  "dialog.stopRun": "停止執行",
  "tool.write_file": "這會在你的資料夾建立或覆寫檔案。",
  "tool.edit_file": "這會修改你資料夾中的檔案。",
  "tool.notebook_edit": "這會修改你資料夾中的筆記本。",
  "tool.undo_file": "這會把檔案還原成先前編輯前的樣子。",
  "tool.run_command": "這會在這台電腦上執行指令。",
  "tool.web_fetch": "這會從網際網路下載網頁。",
  "tool.web_search": "這會把你的查詢送到網際網路上的搜尋服務。",
  "tool.spawn_subagent": "這會啟動第二個代理執行。",
  "tool.memory_write": "這會儲存一則筆記，代理在之後的對話中會看到。",
  "tool.message_send": "這會傳送訊息給另一個代理。",
  "tool.swarm_dispatch": "這會把工作交給另一個代理。",
  "tool.schedule_create": "這會排定稍後執行的工作，執行時不會再詢問。",
  "tool.schedule_cancel": "這會取消已排定的工作。",
  "tool.task_create": "這會啟動在背景持續執行的工作。",
  "tool.task_stop": "這會停止背景工作。",
  "tool.read_file": "這會讀取你資料夾中的檔案。",
  "tool.glob_files": "這會列出你資料夾中的檔案。",
  "tool.search_files": "這會在你的資料夾中搜尋檔案。",
  "tool.grep": "這會搜尋你資料夾中檔案的內容。",

  "action.fork": "分支",
  "action.copy": "複製",
  "action.copied": "已複製",
  "action.regenerate": "重新產生",
  "action.copyCode": "複製程式碼",
  "conversation.label": "對話",
  "message.you": "你的訊息",
  "message.files": "附加的檔案",
  "message.assistant": "LoopPlane 的訊息",
  "jump.latest": "跳到最新",
  "reasoning.label": "思考過程",
  "reasoning.details": "思考內容",

  "toolRow.state.running": "執行中",
  "toolRow.state.success": "成功",
  "toolRow.state.failure": "失敗",
  "toolRow.state.denied": "你已拒絕",
  "toolRow.state.outOfScope": "超出資料夾範圍",
  "toolRow.answered": "你回答：{answer}",
  "toolRow.input": "輸入",
  "toolRow.result": "結果",
  "toolRow.noResult": "沒有輸出",
  "toolRow.details": "{name} 工具詳細資料",
  "toolRow.reference": "成品參照",
  "toolRow.attachReference": "附加參照",

  "question.label": "問題",
  "question.send": "送出",
  "question.answer": "你的回答",
  "question.answerPlaceholder": "輸入你的回答",
  "question.hintMany": "可複選，請選擇一個或多個",
  "question.hintOne": "請選擇一個",


  "status.priced": "已計價",
  "status.partially_unpriced": "部分計價",
  "status.unpriced": "未計價",
  "status.available": "可用",
  "status.unavailable": "無法使用",
  "status.enabled": "已啟用",
  "status.disabled": "已停用",
  "status.within": "額度內",
  "status.near": "接近上限",
  "status.exceeded": "已超出",
  "status.unknown": "未知",
  "status.fallback": "備用",
  "status.host-default": "主機預設",
  "status.allow": "允許",
  "status.ask": "詢問",
  "status.deny": "拒絕",

  "common.cancel": "取消",
  "confirm.deleteBody": "「{name}」將被刪除，無法復原。",
  "settings.editingUnavailable": "此伺服器目前無法編輯，所以無法儲存變更。",
  "settings.model.pickToSave": "請先選擇一個模型，才能儲存為預設。",

  "inspection.tab.skills": "技能",
  "inspection.tab.tools": "工具",
  "inspection.tab.mcp": "MCP",
  "inspectionStatus.available": "可用",
  "inspectionStatus.read_only": "唯讀",
  "inspectionStatus.priced": "已計價",
  "inspectionStatus.unpriced": "未計價",
  "inspectionStatus.partially_unpriced": "部分計價",
  "inspectionStatus.unavailable": "無法使用",
  "inspectionStatus.unknown": "未知",
  "inspectionFoot.model": "模型",
  "inspectionFoot.cost": "這個對話的花費",
  "inspectionFoot.context": "已用上下文",
  "inspectionFoot.approvalMode": "核可模式",
  "inspectionFoot.folder": "資料夾",
  "inspectionFoot.tools": "工具",
  "inspectionFoot.uploads": "上傳檔案",
  "inspectionFoot.artifacts": "產出物",
  "inspectionFoot.schedules": "排程",
  "inspectionFoot.monthly": "本月累計花費",
  "inspectionFoot.toolsAvailable": "{n} 個可用",
  "inspectionFoot.money": "US${amount}",
  "inspectionFoot.unavailable.one": "{n} 項無法取得",
  "inspectionFoot.unavailable.other": "{n} 項無法取得",
  "shell.openSessions": "已開啟的對話",
  "shell.closePane": "關閉 {title}",

  "rail.label": "主要導覽",
  "rail.newConversation": "新對話",
  "rail.conversations": "對話",
  "rail.settings": "設定",
  "rail.logOut": "登出",
  "navigation.label": "對話",
  "navigation.close": "關閉對話清單",
  "activity.label": "活動",
  "activity.hint": "工具呼叫、核可與結果會依序出現在這裡,並顯示各自花的時間。",
  "activity.elapsed": "已執行 {time}",
  "activity.entryElapsed": "已執行 {time}",
  "activity.limit": "上限 {time}",
  "activity.unit.ms": "ms",
  "activity.unit.s": "秒",
  "activity.target.in": "於",
  "activity.noTools": "這次執行沒有用到工具。",
  "activity.timeline": "工具呼叫",
  "activity.waiting": "等待核可",
  "activity.interrupted": "已中斷",
  "activity.cancelled": "已取消",
  "activity.noResult": "還沒有結果",
  "activity.files": "涉及的檔案",
  "activity.file.read": "讀取",
  "activity.file.changed": "已修改",
  "activity.file.waiting": "等待核可",
  "activity.result.done": "完成",
  "activity.result.none": "沒有符合項目",
  "activity.result.matches.one": "1 個檔案中 1 處符合",
  "activity.result.matches.inOne": "1 個檔案中 {n} 處符合",
  "activity.result.matches.other": "{files} 個檔案中 {n} 處符合",
  "activity.result.lines.one": "1 行",
  "activity.result.lines.other": "{n} 行",
  "activity.result.files.one": "1 個檔案",
  "activity.result.files.other": "{n} 個檔案",
  "activity.result.wrote": "已寫入 {n} 個字元",
  "activity.result.edited": "已編輯",
  "transcript.usedTools.one": "用了 1 個工具",
  "transcript.usedTools.other": "用了 {n} 個工具",
  "message.file.picture": "圖片（{type}）",
  "message.file.unnamed": "附加的檔案",
  "past.readOnly": "這是先前的對話，目前只能閱讀。想繼續聊，請開始新對話。",
  "past.newChat": "開始新對話",
  "past.tools": "這段對話用過的工具",
  "past.noTools": "這段對話沒有用到工具。",
  "past.failed": "現在讀不到這段對話的內容",
  "past.failed.hint": "可能是網路或伺服器暫時有問題。這段對話還在清單裡。",
  "past.retry": "再試一次",
  "past.empty": "這段對話裡沒有任何訊息",
  "past.empty.hint": "它開啟過，但沒有送出過訊息。",
  "past.not-stored": "這段對話的內容沒有保存",
  "past.not-stored.hint": "這個伺服器不保存對話。",
  "past.ending.stopped.reply": "已停止：上面的回覆沒有寫完。",
  "past.ending.stopped.noReply": "已停止：沒有產生回覆。",
  "past.ending.failed.reply": "失敗：這次執行因錯誤而停止，上面的回覆沒有寫完。",
  "past.ending.failed.noReply": "失敗：這次執行因錯誤而停止，沒有產生回覆。",
  "past.ending.limited.reply": "已達上限而停止：上面的回覆可能沒有寫完。",
  "past.ending.limited.noReply": "已達上限而停止：沒有產生回覆。",
  "past.ending.cut-off.reply": "沒有跑完：這次執行中途中斷，上面的回覆沒有寫完。",
  "past.ending.cut-off.noReply": "沒有跑完：這次執行中途中斷，沒有產生回覆。",
  "past.ending.not-over.reply": "還沒結束：讀取時，這次執行還在進行。",
  "past.ending.not-over.noReply": "還沒結束：讀取時，這次執行還在進行。",
  "composer.stop": "停止",
  "conversations.today": "今天",
  "conversations.yesterday": "昨天",
  "conversations.earlier": "更早",
  "conversations.search": "搜尋對話",
  "conversations.empty": "還沒有任何對話",
  "conversations.noMatches": "沒有符合的對話",
  "runState.idle": "就緒",
  "runState.streaming": "回覆中…",
  "runState.tool": "正在執行工具",
  "runState.approval": "等待你核可",
  "runState.completed": "已完成",
  "runState.stopped": "已由你停止",
  "runState.failed": "失敗",
  "runState.limited": "已達上限而停止",
  "audit.label": "回合稽核",
  "audit.loading": "正在載入回合稽核…",
  "audit.unavailable": "無法使用回合稽核。",
  "audit.empty": "沒有稽核紀錄。",
  "audit.state.completed": "已完成",
  "audit.state.interrupted": "已中斷",
  "audit.reason.natural-completion": "正常完成",
  "audit.reason.turn-budget-exhausted": "已達回合上限",
  "audit.reason.cancelled": "已取消",
  "audit.reason.unrecoverable-error": "因錯誤而停止",
  "audit.reason.budget-exceeded": "已超出預算",
  "audit.turnOrdinal": "第 {n} 回合",
  "audit.checkpoint": "檢查點 {n}",
  "capabilities.label": "功能狀態",
  "capabilities.unavailable": "無法使用功能狀態。",

  "terminated.turn.one": "{n} 個回合",
  "terminated.turn.other": "{n} 個回合",
  "terminated.reason.natural-completion": "正常完成",
  "terminated.reason.turn-budget-exhausted": "已達回合上限",
  "terminated.reason.cancelled": "已取消",
  "terminated.reason.unrecoverable-error": "因錯誤而停止",
  "terminated.reason.budget-exceeded": "已超出預算",
  "terminated.reason.stoppedByUser": "已由你停止",
  "terminated.failed.title": "因錯誤而停止",
  "terminated.failed.detail": "這則回覆沒有完成。",
  "terminated.failed.retry": "重試",
  "runEnding.stopped.byUser": "已保留回覆到停止為止的部分。執行中的工具已取消。",
  "runEnding.stopped.other": "已保留回覆到停止為止的部分。執行中的工具已取消。",
  "runEnding.failed": "這次執行因錯誤而停止,回覆沒有完成。請檢查網路連線和模型供應商,然後重試。",
  "runEnding.limited.turns": "這次執行已用完允許的回合數。可以傳送後續訊息繼續,或開一個新對話。",
  "runEnding.limited.budget": "這次執行已達花費上限。請提高上限後再傳送後續訊息,或開一個新對話。",
  "runEnding.cause.auth-rejected": "模型供應商拒絕了 API 金鑰。請檢查金鑰和權限,然後重試。",
  "runEnding.cause.model-not-found": "模型供應商找不到這個模型。請換一個模型或檢查名稱,然後重試。",
  "runEnding.cause.rate-limited": "模型供應商收到太多請求。請稍等一下再重試。",
  "runEnding.cause.provider-unavailable": "模型供應商忙碌或發生問題。請稍等一下再重試。",
  "runEnding.cause.connection-failed": "連不上模型供應商。請檢查網路連線,然後重試。",
  "runEnding.cause.billing": "模型供應商帳戶的額度已用完。請檢查帳務設定,然後重試。",
  "runEnding.cause.context-too-long": "對話太長,超出這個模型的上限。請開一個新對話。",
  "runEnding.cause.output-limit": "回覆達到輸出上限而被截斷。可以傳送後續訊息請它繼續。",
  "runEnding.cause.declined": "模型拒絕回答。可以換個說法再試一次。",
  "runEnding.cause.prompt-blocked": "這則訊息被應用程式設定的規則擋下,模型沒有收到。",
  "runEnding.followUp": "輸入後續訊息",
  "notices.title": "注意事項",
  "notices.price.title": "費用上限沒有生效",
  "notices.price.detail": "這個模型沒有設定價格,無法計算費用。這不會中斷執行。",
  "notices.ledger.title": "每月上限沒有生效",
  "notices.ledger.detail": "讀不到之前的用量紀錄。這不會中斷執行。",
  "notices.input-rejected.title": "訊息沒有送出",
  "notices.input-rejected.detail": "另一次執行還在進行。請等它結束後再傳送。",
  "notices.reply-ignored.title": "你的回應沒有生效",
  "notices.reply-ignored.detail": "這個請求已經處理過,或已經失效。",
  "notices.record-lost.title": "先前的對話有部分遺失",
  "notices.record-lost.detail": "有一筆儲存的紀錄讀不到,已略過。",
  "notices.call-repaired.title": "上次有工具被中斷",
  "notices.call-repaired.detail": "它沒有回報結果,已記錄為中斷。",
  "notices.compacted.title": "較早的訊息已精簡",
  "notices.compacted.detail": "對話變得很長,最早的部分已改為保留摘要。這不會中斷執行。",
  "notices.blocked.title": "有規則擋下了訊息",
  "notices.rule-skipped.title": "有規則被略過",
  "notices.rule-skipped.detail": "應用程式設定的規則執行失敗,所以沒有套用。",
  "notices.unknown.title": "應用程式回報了一個狀況",
  "runEnding.reason": "原因:{reason}",
  "empty.title": "開始一段對話",
  "empty.hint": "直接發問,或告訴我你想完成什麼。",
};

/** The vocabulary per locale; English is the last resort for any other. */
export const VOCABULARY: Record<string, Record<string, string>> = {
  en: VOCABULARY_EN,
  "zh-TW": VOCABULARY_ZH_TW,
};

/**
 * Key for a status the host projects as an enum (`priced`, `within`, ...). The
 * translation of an unlisted value is the key itself, so a caller shows the raw
 * value rather than the key — see `useStatusLabel`.
 */
export function statusKey(value: string): string {
  return `status.${value}`;
}
