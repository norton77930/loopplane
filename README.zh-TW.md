<p align="center">
  <img src="docs/logo.svg" width="64" height="64" alt="LoopPlane 標誌">
</p>

<h1 align="center">LoopPlane</h1>

<h3 align="center">每個工具呼叫，都經過同一道關卡。</h3>

<p align="center">
  把 AI agent 放進自己產品的 Python 執行環境。<br>
  它能做什麼由你決定，做過什麼你看得到，重新啟動後對話還在。
</p>

<p align="center">
  <img src="docs/media/readme-gate-zh-TW.gif" width="100%"
    alt="要 agent 告訴所有客戶上市改期；find_contacts 因為規則允許而通過關卡，send_email 停在關卡前詢問，按下拒絕後，寄出的信停在 0">
</p>

<p align="center"><sub>這是動畫，不是螢幕錄影。步驟和真實執行一致：查詢直接執行、不用問，只有寄信會停下來問，拒絕之後工具不會執行。</sub></p>

<table align="center">
  <tr>
    <td align="center" width="220"><h2>1</h2>道關卡管所有工具<br><sub>內建工具、你自己的工具、MCP 工具</sub></td>
    <td align="center" width="220"><h2>5</h2>家模型供應商<br><sub>Anthropic、OpenAI、Gemini、OpenRouter、Ollama</sub></td>
    <td align="center" width="220"><h2>4,200+</h2>項測試<br><sub>CI 在 Ubuntu 和 Windows 上執行</sub></td>
  </tr>
</table>

<p align="center">
  <a href="https://github.com/norton77930/loopplane/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/norton77930/loopplane/ci.yml?branch=main&style=flat-square&labelColor=16181d&label=CI" alt="CI"></a>
  <a href="https://github.com/norton77930/loopplane/releases/latest"><img src="https://img.shields.io/github/v/release/norton77930/loopplane?style=flat-square&labelColor=16181d" alt="最新版本"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2ea44f?style=flat-square&labelColor=16181d" alt="MIT 授權"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-2ea44f?style=flat-square&labelColor=16181d" alt="Python 3.12 以上">
</p>

<p align="center">
  <a href="#安裝"><b>安裝</b></a> · <a href="#你的工具mcp-工具同一套規則">怎麼運作</a> · <a href="#和其他工具的差別">比較</a> · <a href="docs/README.md">文件（英文）</a> · <a href="README.md">English</a>
</p>

## 你的工具、MCP 工具，同一套規則

<p align="center">
  <img src="docs/media/readme-rules-zh-TW.gif" width="100%"
    alt="三個呼叫來到同一道關卡：內建的 read_file 直接執行，你自己的 refund_order 先問你，MCP 伺服器的 crm:delete_customer 被擋下">
</p>

**不是每次都要你審核。** 安全的工具直接執行，只有重要的才停下來問；也可以選現成的模式：
自動接受改檔、完全不問，或只做計畫。內嵌使用時，沒有設定規則之前，工具會直接放行。
[設定規則（英文）](docs/guides/agent-tools-and-permissions.md)

## 做過什麼都看得到

<p align="center">
  <img src="docs/media/readme-trace-zh-TW.gif" width="100%"
    alt="事件從 user-input 到 tool-call-completed 一條條出現，最後標出 approval-resolved：拒絕，由審查的人決定。是誰拒絕的？是你">
</p>

每次執行都是一串有順序的事件：要求了什麼、哪個工具執行了、誰核准的、怎麼結束。
可以顯示在你自己的介面，也能送到 OpenTelemetry。[追蹤一次執行（英文）](docs/observability-debug.md)

## 重新啟動後接著做

<p align="center">
  <img src="docs/media/readme-resume-zh-TW.gif" width="100%"
    alt="訂好會議室後程式被強制關掉，從儲存的地方重新打開對話，再要求改晚一小時，它仍然知道是哪一場會議">
</p>

對話可以存在檔案、SQLite 或 Postgres。當機或重新部署之後，重新打開就能繼續。
[儲存對話（英文）](docs/embedding-host.md)

## 和其他工具的差別

| | **LoopPlane** | LangGraph／LangChain | OpenAI Agents SDK | Claude Agent SDK | Pydantic AI |
| --- | --- | --- | --- | --- | --- |
| 工具核准設在哪裡 | 一套政策管所有工具 | 在 middleware 裡依工具名稱設定 | 逐一設在工具上，本機 MCP 伺服器另外設定 | 用規則、模式和 callback 管所有工具 | 設在單一工具或一組工具上 |
| 同一套政策涵蓋 MCP 工具 | 是 | 未說明 | 另外設定 | 是 | 是，要把 MCP 工具組包起來 |
| 重新啟動後繼續 | 檔案、SQLite、Postgres | SQLite、Postgres、MongoDB | SQLite、Redis、SQLAlchemy 等 | 本機檔案，或自己的儲存層 | 自己存訊息，或用 durable engine |
| 美元上限 | 有，每一輪結束後檢查（見[限制](#已知限制)） | 未說明 | 未說明 | 有，以估算值判斷 | 有，盡力而為 |
| 內附的介面 | CLI、HTTP API、網頁、桌面 | 沒看到 | 沒看到 | 執行 Claude Code 程式 | 終端機和網頁聊天 |

<sub>2026-12-31 依各產品的公開文件整理。「未說明」和「沒看到」表示我們讀到的頁面沒有提到。有錯歡迎開 issue 指正。</sub>

想自己畫出每個步驟，選 LangGraph；想要 Claude Code 原本的行為，選 Claude Agent SDK。
規則、紀錄和儲存都要握在**自己**手上，就選 LoopPlane。

## 安裝

需要 **Python 3.12 以上**。LoopPlane 還沒上 PyPI，請從 GitHub 安裝：

```sh
pip install "loopplane[anthropic] @ git+https://github.com/norton77930/loopplane@v0.9.0"
```

`anthropic` 可以換成 `openai`、`gemini`、`web` 或其他[選裝套件](docs/getting-started.md#extras)。
不用金鑰就能試 CLI：

```sh
loopplane chat
```

寫進你自己的程式：

```python
host = LoopPlaneHost(RuntimeConfig(
    model=model,                              # Anthropic、OpenAI、Gemini、OpenRouter、Ollama
    tools=(ToolSpec(SEND, send_email),),
    approval=ApprovalPolicy(default="ask"),
))
await host.run("寄信給所有人。", on_event, on_approval=ask)
```

[完整程式（英文）](docs/getting-started.md#see-the-gate-work)不用金鑰就能跑。LoopPlane 也附有
[CLI](docs/cli.md)、[HTTP API](docs/web-api-host.md)、[網頁](docs/web-frontend.md)和[桌面 app](docs/desktop-gui.md)。

## 已知限制

- **內嵌使用時，工具預設直接放行。** 給它會改變東西的工具之前，請先設定核准政策。
- **美元上限不是硬性停止。** 它在一輪結束後才檢查，所以每則新訊息仍可能多花一輪的費用，
  而且提示快取的讀取計價不正確（[#41](https://github.com/norton77930/loopplane/issues/41)）。請同時在供應商那邊設定上限。
- **桌面 app 還沒有安裝檔**，要從原始碼執行。
- **1.0 之前**，次版本可能改變 API。升級前請先看[更新紀錄](CHANGELOG.md)。

## 文件

以下都是英文：[入門](docs/getting-started.md) · [功能總覽](docs/capabilities.md) ·
[API 參考](docs/api-reference.md) · [所有指南](docs/README.md) · [範例](examples/README.md)

## 參與開發

歡迎開 issue 和 pull request。請先看 [CONTRIBUTING.md](CONTRIBUTING.md)，裡面的 hazard map
列出看起來像錯誤、其實是刻意保留的地方。[GOVERNANCE.md](GOVERNANCE.md) 說明什麼事由誰決定。
發現漏洞請依 [SECURITY.md](SECURITY.md) 私下回報。

## 授權

[MIT](LICENSE)
