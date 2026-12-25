// One stored conversation, as `GET /v1/sessions/{id}/messages` answers it, in both languages:
// four runs over two days. The capture views and the tests read it from here.

import type { StoredConversation, StoredItem } from "../state/storedMessages";
import type { FixtureLocale } from "./redesign";

type Block = Extract<StoredItem, { role: string }>["blocks"][number];

export const OLD_CONVERSATION_TITLE: Record<FixtureLocale, string> = {
  en: "Why does the build fail on CI?",
  "zh-TW": "為什麼 CI 上建置會失敗？",
};

/** The list already has a conversation with that title; there it is called this instead. */
export const OTHER_CONVERSATION_TITLE: Record<FixtureLocale, string> = {
  en: "Update the dependencies",
  "zh-TW": "更新相依套件",
};

const TEXT = {
  en: {
    ask1: "The build has failed on CI since yesterday, but it works on my machine. Here is a picture of the error and the log. Find the cause.",
    look: "I'll look at the build settings and the lockfile first.",
    answer1:
      "`package-lock.json` was not updated along with `package.json`:\n\n- `package.json` asks for `vite` 6; the lockfile still holds version 5.\n- CI runs `npm ci`, which stops as soon as the two differ.\n- `npm install` on your machine fixes the difference by itself, so you never see it.\n\nUpdating the lockfile and committing it solves this.",
    ask2: "Don't change anything yet. List the other packages that differ.",
    partial: "Apart from `vite`, these two differ as well:\n\n- `typescript`: 5.6 against 5.4",
    ask3: "Please finish the list.",
    ask4: "Update the lockfile now and run the build again.",
    doing: "I'll update the lockfile and then run the build.",
    answer4:
      "The lockfile is updated and the build passes.\n\nThe first run failed because `node_modules` still held the old version; after a clean install it went through in 38 seconds. Please commit `package-lock.json`.",
  },
  "zh-TW": {
    ask1: "CI 上的建置從昨天開始失敗，但我的電腦上正常。附上錯誤畫面和記錄檔，請找出原因。",
    look: "我先看建置設定和 lockfile。",
    answer1:
      "`package-lock.json` 沒有跟著 `package.json` 一起更新：\n\n- `package.json` 要求 `vite` 6，lockfile 還停在 5。\n- CI 執行的是 `npm ci`，兩邊不一致就會直接停止。\n- 你的電腦用 `npm install`，它會自己補上差異，所以看不出問題。\n\n更新 lockfile 並提交，就能修好。",
    ask2: "先不要改。列出還有哪些套件也不一致。",
    partial: "除了 `vite`，這兩個也不一致：\n\n- `typescript`：5.6 和 5.4",
    ask3: "請把清單列完。",
    ask4: "現在更新 lockfile，然後重跑一次建置。",
    doing: "我會先更新 lockfile，再執行建置。",
    answer4:
      "lockfile 已更新，建置通過了。\n\n第一次失敗是因為 `node_modules` 裡還是舊版本；清除後重新安裝，38 秒就完成建置。請記得提交 `package-lock.json`。",
  },
} as const;

/** The conversation; `day` is the day of its last run. */
export function oldConversation(locale: FixtureLocale, day: Date): StoredConversation {
  const w = TEXT[locale];
  const items: StoredItem[] = [];
  let position = 1;
  const at = (daysBefore: number, hour: number, minute: number): string => {
    const date = new Date(day);
    date.setDate(date.getDate() - daysBefore);
    date.setHours(hour, minute, 0, 0);
    return date.toISOString();
  };
  const said = (recorded_at: string, role: "user" | "assistant" | "tool", ...blocks: Block[]) =>
    items.push({ position: ++position, recorded_at, role, blocks });
  const ended = (recorded_at: string, reason: string, turns_taken: number) =>
    items.push({ position: ++position, recorded_at, ended: reason, turns_taken });
  const text = (value: string): Block => ({ kind: "text", text: value });
  const call = (n: number, tool_name: string, input: Record<string, unknown>): Block => ({ kind: "tool-call", call_id: `old-${n}`, tool_name, input });
  const result = (n: number, value: string, outcome: "success" | "failure" = "success"): Block => ({
    kind: "tool-result",
    call_id: `old-${n}`,
    outcome,
    outputs: [{ kind: "text", text: value }],
  });
  const lines = (count: number) => Array.from({ length: count }, (_, index) => `line ${index + 1}`).join("\n");

  // Run 1: a picture and a file, three tools, finished.
  const first = at(1, 14, 32);
  said(first, "user", { kind: "image", format: "image/png" }, { kind: "attached-file" }, text(w.ask1));
  said(
    first,
    "assistant",
    text(w.look),
    call(1, "grep", { pattern: '"vite"', path: "package-lock.json" }),
    call(2, "read_file", { path: "package.json" }),
    call(3, "read_file", { path: ".github/workflows/ci.yml" }),
  );
  said(first, "tool", result(1, 'package-lock.json:418: "vite": "5.4.10"\npackage-lock.json:9120: "vite": "5.4.10"'));
  said(first, "tool", result(2, lines(64)));
  said(first, "tool", result(3, lines(118)));
  said(first, "assistant", text(w.answer1));
  ended(at(1, 14, 33), "natural-completion", 2);

  // Run 2: stopped half way through its answer; what was written of it is stored.
  const second = at(1, 14, 41);
  said(second, "user", text(w.ask2));
  said(second, "assistant", text(w.partial));
  ended(second, "cancelled", 1);

  // Run 3: failed before any answer. The records keep no cause.
  const third = at(1, 14, 43);
  said(third, "user", text(w.ask3));
  ended(third, "unrecoverable-error", 0);

  // Run 4, the next day: three tools, one of which failed, finished.
  const fourth = at(0, 9, 12);
  said(fourth, "user", text(w.ask4));
  said(fourth, "assistant", text(w.doing), call(4, "run_command", { command: "npm install --package-lock-only" }));
  said(fourth, "tool", result(4, "up to date, audited 812 packages in 6s"));
  said(fourth, "assistant", call(5, "run_command", { command: "npm run build" }));
  said(fourth, "tool", result(5, "error: vite 5.4.10 does not satisfy ^6.0.0", "failure"));
  said(fourth, "assistant", call(6, "run_command", { command: "npm ci && npm run build" }));
  said(fourth, "tool", result(6, "built in 38.21s"));
  said(fourth, "assistant", text(w.answer4));
  ended(at(0, 9, 14), "natural-completion", 4);

  return { open: false, running: false, stored: true, items };
}

/** What is written on in it, and how the reply to that begins: before its tool, and after it. */
export const NEXT_MESSAGE: Record<FixtureLocale, string> = {
  en: "Now check whether the desktop app has the same problem.",
  "zh-TW": "接著檢查桌面版有沒有同樣的問題。",
};
export const NEXT_REPLY: Record<FixtureLocale, [string, string]> = {
  en: [
    "I'll compare the desktop app's `package.json` with the lockfile in the same way.",
    "The desktop app asks for `vite` 6 as well, and it shares the lockfile you just updated, so",
  ],
  "zh-TW": [
    "我用同樣的方式比對桌面版的 `package.json` 和 lockfile。",
    "桌面版要求的也是 `vite` 6，而且和網頁版共用剛更新過的 lockfile，所以",
  ],
};

/** A title with no room in one line. */
export const LONG_CONVERSATION_TITLE: Record<FixtureLocale, string> = {
  en: "Why does the build fail on CI since yesterday although it still works on my own machine?",
  "zh-TW": "為什麼 CI 上的建置從昨天開始一直失敗，但在我自己的電腦上重新安裝之後卻完全正常？",
};

/** What is written on in a branch of it, made at the first answer, and the reply. */
export const BRANCH_MESSAGE: Record<FixtureLocale, string> = {
  en: "Can we go back to vite 5 instead and leave the lockfile alone?",
  "zh-TW": "如果不改 lockfile，把 vite 降回 5，可以嗎？",
};
export const BRANCH_REPLY: Record<FixtureLocale, string> = {
  en: "Yes, the build would pass, but I'd only do it for now:\n\n- `package.json` then asks for `vite` 5 again, which matches the lockfile.\n- You lose the update to version 6 and have to do it again later.",
  "zh-TW": "可以，建置會通過，但只適合當暫時的做法：\n\n- `package.json` 改回要求 `vite` 5，就和 lockfile 一致了。\n- 升級到 6 的部分會退回去，之後還得再做一次。",
};
