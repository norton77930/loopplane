// Fixture data for the redesign captures (issue #72). Equal to the prototype's
// fixtures.js for direction B; every capture state reads its text from here.
// Words follow GLOSSARY.md: conversation / run / folder. Paths and keys are made up.
// The one renamed field is ui.tokenLabel (the prototype's ui.token). "labels" holds the
// words direction B's prototype kept in variant-b.js (activity column, results, settings).

const en = {
  "app": "LoopPlane",
  "ui": {
    "newConversation": "New conversation",
    "search": "Search conversations",
    "folders": "Folders",
    "bindFolder": "Bind a folder…",
    "remove": "Remove",
    "settings": "Settings",
    "backup": "Backup and restore",
    "send": "Send",
    "stop": "Stop",
    "messagePlaceholder": "Message LoopPlane…",
    "attach": "Attach",
    "allow": "Allow",
    "allowConversation": "Allow for this conversation",
    "deny": "Deny",
    "stopRun": "Stop run",
    "jumpLatest": "Jump to latest",
    "today": "Today",
    "yesterday": "Yesterday",
    "earlier": "Earlier",
    "inspection": "Inspection",
    "unavailableCount": (n: number): string => `${n} items unavailable`,
    "emptyTitle": "Start a conversation",
    "emptyHint": "Ask about the files in the bound folder, or anything else.",
    "noFolder": "No folder bound. File tools are off until you bind one.",
    "logIn": "Log in",
    "tokenHint": "Paste the token your host prints at start-up.",
    "themeLight": "Light",
    "themeDark": "Dark",
    "language": "Language",
    "copy": "Copy",
    "elapsed": "elapsed",
    "limit": "limit",
    "tokenLabel": "Access token"
  },
  "states": {
    "streaming": "Replying…",
    "tool": "Running a tool",
    "approval": "Waiting for your approval",
    "completed": "Completed",
    "stopped": "Stopped by you",
    "failed": "Failed",
    "limited": "Stopped at a limit"
  },
  "folders": [
    {
      "name": "loopplane",
      "path": "D:\\src\\loopplane",
      "status": "Ready"
    },
    {
      "name": "notes",
      "path": "D:\\docs\\notes",
      "status": "Ready"
    },
    {
      "name": "old-site",
      "path": "E:\\archive\\old-site",
      "status": "Missing"
    }
  ],
  "conversations": [
    {
      "title": "Fix the flaky restore test",
      "folder": "loopplane",
      "group": "today",
      "time": "14:20",
      "state": "tool"
    },
    {
      "title": "Summarise the release notes",
      "folder": "notes",
      "group": "today",
      "time": "11:02",
      "state": "completed"
    },
    {
      "title": "Why does the build fail on CI?",
      "folder": "loopplane",
      "group": "today",
      "time": "09:41",
      "state": "failed"
    },
    {
      "title": "Rename folder to workspace in docs",
      "folder": "loopplane",
      "group": "yesterday",
      "time": "18:30",
      "state": "stopped"
    },
    {
      "title": "Draft a reply to the design review",
      "folder": null,
      "group": "yesterday",
      "time": "16:05",
      "state": "completed"
    },
    {
      "title": "Long essay on the history of clocks",
      "folder": null,
      "group": "earlier",
      "time": "Dec 6",
      "state": "limited"
    },
    {
      "title": "Plan the 097 spec",
      "folder": "notes",
      "group": "earlier",
      "time": "Dec 4",
      "state": "completed"
    }
  ],
  "current": {
    "title": "Fix the flaky restore test",
    "folder": "loopplane",
    "model": "claude-sonnet-5-5",
    "user": "The restore test fails about once in a hundred runs on Windows. Find out why and propose a fix.",
    "replyStart": "I'll look at the test and the rename path it exercises first.",
    "replyMore": "The failure is a `PermissionError` from `os.replace` when the antivirus scanner still holds the temp file. The sidecar renames without a retry, so one locked handle fails the whole restore.",
    "replyDone": "**Proposed fix:** retry `os.replace` up to five times with a short back-off when Windows returns error 5, and log each retry. I can write the change and a test that simulates the locked file.",
    "tools": [
      {
        "name": "grep",
        "target": "os.replace  in  apps/desktop/sidecar",
        "status": "done",
        "ms": 840,
        "result": "3 matches in 2 files"
      },
      {
        "name": "read_file",
        "target": "apps/desktop/sidecar/restore.py",
        "status": "done",
        "ms": 120,
        "result": "212 lines"
      },
      {
        "name": "run_command",
        "target": "pytest tests/desktop/test_restore.py -x --count 200",
        "status": "running",
        "ms": 47000,
        "limitMs": 120000,
        "result": ""
      }
    ],
    "question": {
      "prompt": "Which fix should I make for the locked temporary file?",
      "options": [
        "Retry the rename with a short back-off",
        "Write under a new name, then swap",
        "Leave the code and document the failure"
      ],
      "open": "How many times should the rename be tried before the restore fails?",
      "long": "Before I change the sidecar I need your decision. The rename fails when the antivirus scanner still holds the temporary file, and the same path is used by the backup, the restore and the move of a bound folder. The rename fails when the antivirus scanner still holds the temporary file, and the same path is used by the backup, the restore and the move of a bound folder. The rename fails when the antivirus scanner still holds the temporary file, and the same path is used by the backup, the restore and the move of a bound folder. The rename fails when the antivirus scanner still holds the temporary file, and the same path is used by the backup, the restore and the move of a bound folder. Which of these should the fix cover?"
    },
    "longFile": "apps/desktop/sidecar/storage/conversation_records/recovery/windows/atomic_replace_with_retry_and_backoff_for_locked_temporary_files.py",
    "earlier": [
      {
        "prompt": "What does the restore step do before it replaces a file?",
        "reply": "It writes the new content to a temporary file next to the target, checks its size and digest, and only then renames it over the target. A reader sees the old file or the new one, never half of one."
      },
      {
        "prompt": "Which tests cover that rename?",
        "reply": "`tests/desktop/test_restore.py` covers the normal path and a missing target. Nothing in it holds the temporary file open while the rename runs, which is the case that fails on Windows."
      }
    ],
    "approval": {
      "tool": "write_file",
      "summary": "Creates or overwrites a file in the folder.",
      "file": "apps/desktop/sidecar/restore.py",
      "change": "+14 −2 lines",
      "diff": [
        "- os.replace(tmp, target)",
        "+ for attempt in range(5):",
        "+     try:",
        "+         os.replace(tmp, target)",
        "+         break",
        "+     except PermissionError:",
        "+         time.sleep(0.05 * (attempt + 1))"
      ]
    },
    "endings": {
      "completed": {
        "line": "Completed · 3 turns · 41 s",
        "detail": ""
      },
      "stopped": {
        "line": "Stopped by you · 1 turn · 12 s",
        "detail": "The partial reply is kept. Tools that were running were cancelled."
      },
      "failed": {
        "line": "Failed · 0 turns",
        "detail": "The provider rejected the API key (HTTP 401). Check the key in Settings → Provider, then retry.",
        "action": "Open provider settings"
      },
      "limited": {
        "line": "Stopped at the context limit · 12 turns",
        "detail": "The conversation reached 196,000 of 200,000 tokens. Compact it to continue, or start a new conversation.",
        "action": "Compact and continue"
      }
    },
    "usage": {
      "turn": "2,141 in / 185 out",
      "total": "8,823 in / 3,349 out",
      "cost": "$0.042",
      "context": "38%"
    }
  },
  "longCode": {
    "user": "Show me a TypeScript retry helper and print one very long log line.",
    "code": "export async function retry<T>(fn: () => Promise<T>, attempts = 5, delayMs = 50): Promise<T> {\n  let last: unknown;\n  for (let i = 0; i < attempts; i++) {\n    try { return await fn(); }\n    catch (err) { last = err; await new Promise(r => setTimeout(r, delayMs * (i + 1))); }\n  }\n  throw last;\n}",
    "longLine": "abcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghij",
    "lang": "typescript"
  },
  "inspection": [
    {
      "k": "Model",
      "v": "claude-sonnet-5-5"
    },
    {
      "k": "Cost this conversation",
      "v": "$0.042"
    },
    {
      "k": "Context used",
      "v": "38% of 200k"
    },
    {
      "k": "Approval mode",
      "v": "Ask before each write"
    },
    {
      "k": "Folder",
      "v": "loopplane"
    },
    {
      "k": "Tools",
      "v": "7 available"
    }
  ],
  "inspectionUnavailable": [
    "Uploads",
    "Artifacts",
    "Schedules",
    "Month-to-date spend"
  ],
  "settingsTabs": [
    "Provider",
    "Model",
    "Approvals",
    "Memory",
    "Skills",
    "MCP servers",
    "Schedules",
    "Folders"
  ],
  "settingsProvider": {
    "provider": "Anthropic",
    "key": "sk-ant-•••• •••• 7Q2c (stored, encrypted)",
    "model": "claude-sonnet-5-5",
    "status": "Connected · last reply 2 min ago"
  },
  "labels": {
    "activity": "Activity",
    "idle": "Ready",
    "idleHint": "Tool calls, approvals and their results appear here in order, with the time each one takes.",
    "noTools": "This run used no tools.",
    "used": (n: number): string => `used ${n} ${n === 1 ? "tool" : "tools"}`,
    "files": "Files touched",
    "read": "read",
    "waiting": "waiting for approval",
    "cancelled": "Cancelled",
    "file": "File",
    "apiKey": "API key",
    "status": "Status",
    "change": "Change",
    "test": "Test connection",
    "theme": "Theme",
    "logOut": "Log out",
    "conversations": "Conversations",
    "s": "s",
    "testResult": "1 failed in 200 runs",
    "blockReason": "Your message contains a customer number. Remove it, then send it again.",
    "closeOk": "Run finished",
    "english": "English",
    "chinese": "繁體中文",
    "codeTitle": "TypeScript retry helper",
    "dash": "—",
    "tokens": "Tokens",
    "provider": "Provider",
    "model": "Model"
  }
};

export type RedesignFixture = typeof en;
export type RunState = keyof RedesignFixture["states"];

const zhTW: RedesignFixture = {
  "app": "LoopPlane",
  "ui": {
    "newConversation": "新對話",
    "search": "搜尋對話",
    "folders": "資料夾",
    "bindFolder": "綁定資料夾…",
    "remove": "移除",
    "settings": "設定",
    "backup": "備份與還原",
    "send": "送出",
    "stop": "停止",
    "messagePlaceholder": "傳訊息給 LoopPlane…",
    "attach": "附加檔案",
    "allow": "允許",
    "allowConversation": "這個對話都允許",
    "deny": "拒絕",
    "stopRun": "停止執行",
    "jumpLatest": "跳到最新",
    "today": "今天",
    "yesterday": "昨天",
    "earlier": "更早",
    "inspection": "檢視",
    "unavailableCount": (n: number): string => `${n} 項無法取得`,
    "emptyTitle": "開始一段對話",
    "emptyHint": "可以問綁定資料夾裡的檔案,或任何其他事情。",
    "noFolder": "尚未綁定資料夾。綁定之前,檔案工具都是關閉的。",
    "logIn": "登入",
    "tokenHint": "貼上主機啟動時印出的權杖。",
    "themeLight": "淺色",
    "themeDark": "深色",
    "language": "語言",
    "copy": "複製",
    "elapsed": "已執行",
    "limit": "上限",
    "tokenLabel": "存取權杖"
  },
  "states": {
    "streaming": "回覆中…",
    "tool": "正在執行工具",
    "approval": "等待你核可",
    "completed": "已完成",
    "stopped": "已由你停止",
    "failed": "失敗",
    "limited": "已達上限而停止"
  },
  "folders": [
    {
      "name": "loopplane",
      "path": "D:\\src\\loopplane",
      "status": "可用"
    },
    {
      "name": "notes",
      "path": "D:\\docs\\notes",
      "status": "可用"
    },
    {
      "name": "old-site",
      "path": "E:\\archive\\old-site",
      "status": "找不到"
    }
  ],
  "conversations": [
    {
      "title": "修好不穩定的還原測試",
      "folder": "loopplane",
      "group": "today",
      "time": "14:20",
      "state": "tool"
    },
    {
      "title": "整理發行說明摘要",
      "folder": "notes",
      "group": "today",
      "time": "11:02",
      "state": "completed"
    },
    {
      "title": "為什麼 CI 上建置會失敗?",
      "folder": "loopplane",
      "group": "today",
      "time": "09:41",
      "state": "failed"
    },
    {
      "title": "把文件裡的 folder 改名",
      "folder": "loopplane",
      "group": "yesterday",
      "time": "18:30",
      "state": "stopped"
    },
    {
      "title": "草擬設計審查的回覆",
      "folder": null,
      "group": "yesterday",
      "time": "16:05",
      "state": "completed"
    },
    {
      "title": "關於時鐘歷史的長文",
      "folder": null,
      "group": "earlier",
      "time": "12月6日",
      "state": "limited"
    },
    {
      "title": "規劃 097 規格",
      "folder": "notes",
      "group": "earlier",
      "time": "12月4日",
      "state": "completed"
    }
  ],
  "current": {
    "title": "修好不穩定的還原測試",
    "folder": "loopplane",
    "model": "claude-sonnet-5-5",
    "user": "還原測試在 Windows 上大約每一百次會失敗一次。找出原因並提出修法。",
    "replyStart": "我先看這個測試,以及它走過的改名路徑。",
    "replyMore": "失敗是 `os.replace` 丟出的 `PermissionError`:防毒掃描還握著暫存檔時就去改名。sidecar 改名時沒有重試,所以只要一個檔案被鎖住,整個還原就失敗。",
    "replyDone": "**建議修法**:Windows 回傳錯誤 5 時,`os.replace` 最多重試五次、每次稍等一下,並記錄每次重試。我可以寫這個修改,以及一個模擬檔案被鎖住的測試。",
    "tools": [
      {
        "name": "grep",
        "target": "os.replace  於  apps/desktop/sidecar",
        "status": "done",
        "ms": 840,
        "result": "2 個檔案中 3 處符合"
      },
      {
        "name": "read_file",
        "target": "apps/desktop/sidecar/restore.py",
        "status": "done",
        "ms": 120,
        "result": "212 行"
      },
      {
        "name": "run_command",
        "target": "pytest tests/desktop/test_restore.py -x --count 200",
        "status": "running",
        "ms": 47000,
        "limitMs": 120000,
        "result": ""
      }
    ],
    "question": {
      "prompt": "鎖住的暫存檔要用哪一種修法？",
      "options": [
        "改名失敗時短暫退避後重試",
        "先寫成新檔名再交換",
        "保留程式，只在文件記下這個失敗"
      ],
      "open": "改名最多要嘗試幾次，還原才算失敗？",
      "long": "修改 sidecar 之前需要你決定。防毒軟體還握著暫存檔時改名會失敗，而備份、還原與搬移綁定資料夾走的是同一條路徑。防毒軟體還握著暫存檔時改名會失敗，而備份、還原與搬移綁定資料夾走的是同一條路徑。防毒軟體還握著暫存檔時改名會失敗，而備份、還原與搬移綁定資料夾走的是同一條路徑。防毒軟體還握著暫存檔時改名會失敗，而備份、還原與搬移綁定資料夾走的是同一條路徑。防毒軟體還握著暫存檔時改名會失敗，而備份、還原與搬移綁定資料夾走的是同一條路徑。這次的修法要涵蓋哪幾個？"
    },
    "longFile": "apps/desktop/sidecar/storage/conversation_records/recovery/windows/atomic_replace_with_retry_and_backoff_for_locked_temporary_files.py",
    "earlier": [
      {
        "prompt": "還原步驟在取代檔案之前會做什麼?",
        "reply": "先把新內容寫到目標旁邊的暫存檔,核對大小與摘要,確認無誤後才改名蓋過目標。讀的人只會看到舊檔或新檔,不會看到寫到一半的內容。"
      },
      {
        "prompt": "有哪些測試涵蓋這個改名?",
        "reply": "`tests/desktop/test_restore.py` 涵蓋一般路徑,以及目標不存在的情況。裡面沒有任何一個測試在改名時讓暫存檔保持開啟,而 Windows 上失敗的正是這種情況。"
      }
    ],
    "approval": {
      "tool": "write_file",
      "summary": "會在資料夾中建立或覆寫一個檔案。",
      "file": "apps/desktop/sidecar/restore.py",
      "change": "+14 −2 行",
      "diff": [
        "- os.replace(tmp, target)",
        "+ for attempt in range(5):",
        "+     try:",
        "+         os.replace(tmp, target)",
        "+         break",
        "+     except PermissionError:",
        "+         time.sleep(0.05 * (attempt + 1))"
      ]
    },
    "endings": {
      "completed": {
        "line": "已完成 · 3 個回合 · 41 秒",
        "detail": ""
      },
      "stopped": {
        "line": "已由你停止 · 1 個回合 · 12 秒",
        "detail": "已保留回覆到停止為止的部分。執行中的工具已取消。"
      },
      "failed": {
        "line": "失敗 · 0 個回合",
        "detail": "供應商拒絕了 API 金鑰(HTTP 401)。請到「設定 → 供應商」檢查金鑰,然後重試。",
        "action": "開啟供應商設定"
      },
      "limited": {
        "line": "已達上下文上限而停止 · 12 個回合",
        "detail": "這個對話已用掉 200,000 中的 196,000 個 token。壓縮後可以繼續,或開一個新對話。",
        "action": "壓縮並繼續"
      }
    },
    "usage": {
      "turn": "輸入 2,141 / 輸出 185",
      "total": "輸入 8,823 / 輸出 3,349",
      "cost": "US$0.042",
      "context": "38%"
    }
  },
  "longCode": {
    "user": "給我一個 TypeScript 的重試輔助函式,再印出一行很長的紀錄。",
    "code": "export async function retry<T>(fn: () => Promise<T>, attempts = 5, delayMs = 50): Promise<T> {\n  let last: unknown;\n  for (let i = 0; i < attempts; i++) {\n    try { return await fn(); }\n    catch (err) { last = err; await new Promise(r => setTimeout(r, delayMs * (i + 1))); }\n  }\n  throw last;\n}",
    "longLine": "abcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghijabcdefghij",
    "lang": "typescript"
  },
  "inspection": [
    {
      "k": "模型",
      "v": "claude-sonnet-5-5"
    },
    {
      "k": "這個對話的花費",
      "v": "US$0.042"
    },
    {
      "k": "已用上下文",
      "v": "200k 中的 38%"
    },
    {
      "k": "核可模式",
      "v": "每次寫入前詢問"
    },
    {
      "k": "資料夾",
      "v": "loopplane"
    },
    {
      "k": "工具",
      "v": "7 個可用"
    }
  ],
  "inspectionUnavailable": [
    "上傳檔案",
    "產出物",
    "排程",
    "本月累計花費"
  ],
  "settingsTabs": [
    "供應商",
    "模型",
    "核可",
    "記憶",
    "技能",
    "MCP 伺服器",
    "排程",
    "資料夾"
  ],
  "settingsProvider": {
    "provider": "Anthropic",
    "key": "sk-ant-•••• •••• 7Q2c(已加密儲存)",
    "model": "claude-sonnet-5-5",
    "status": "已連線 · 上次回覆在 2 分鐘前"
  },
  "labels": {
    "activity": "活動",
    "idle": "就緒",
    "idleHint": "工具呼叫、核可與結果會依序出現在這裡,並顯示各自花的時間。",
    "noTools": "這次執行沒有用到工具。",
    "used": (n: number): string => `用了 ${n} 個工具`,
    "files": "涉及的檔案",
    "read": "讀取",
    "waiting": "等待核可",
    "cancelled": "已取消",
    "file": "檔案",
    "apiKey": "API 金鑰",
    "status": "狀態",
    "change": "變更",
    "test": "測試連線",
    "theme": "主題",
    "logOut": "登出",
    "conversations": "對話",
    "s": "秒",
    "testResult": "200 次中失敗 1 次",
    "blockReason": "訊息裡有客戶編號,請移除後再傳送。",
    "closeOk": "執行結束",
    "english": "English",
    "chinese": "繁體中文",
    "codeTitle": "TypeScript 重試輔助函式",
    "dash": "—",
    "tokens": "Token",
    "provider": "供應商",
    "model": "模型"
  }
};

export type FixtureLocale = "en" | "zh-TW";

export const REDESIGN_FIXTURES: Record<FixtureLocale, RedesignFixture> = { en, "zh-TW": zhTW };
