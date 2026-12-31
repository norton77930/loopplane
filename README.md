<p align="center">
  <img src="docs/logo.svg" width="64" height="64" alt="LoopPlane logo">
</p>

<h1 align="center">LoopPlane</h1>

<h3 align="center">Every tool call goes through one gate.</h3>

<p align="center">
  A Python runtime for putting an AI agent inside your own product.<br>
  You decide what it may do, you can see what it did, and a conversation survives a restart.
</p>

<p align="center">
  <img src="docs/media/readme-gate-en.gif" width="100%"
    alt="The agent is asked to tell all customers that the launch moved; find_contacts passes the gate because a rule allows it, send_email stops there and asks, Deny is pressed, and the count of emails sent stays at 0">
</p>

<p align="center"><sub>An animation, not a screen recording. The steps are those of a real run: the lookup runs without asking, only sending stops to ask, and after Deny the tool never runs.</sub></p>

<table align="center">
  <tr>
    <td align="center" width="220"><h2>1</h2>gate for every tool call<br><sub>built-in tools, your own and MCP tools</sub></td>
    <td align="center" width="220"><h2>5</h2>model providers<br><sub>Anthropic, OpenAI, Gemini, OpenRouter, Ollama</sub></td>
    <td align="center" width="220"><h2>4,200+</h2>tests<br><sub>CI on Ubuntu and Windows</sub></td>
  </tr>
</table>

<p align="center">
  <a href="https://github.com/norton77930/loopplane/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/norton77930/loopplane/ci.yml?branch=main&style=flat-square&labelColor=16181d&label=CI" alt="CI"></a>
  <a href="https://github.com/norton77930/loopplane/releases/latest"><img src="https://img.shields.io/github/v/release/norton77930/loopplane?style=flat-square&labelColor=16181d" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2ea44f?style=flat-square&labelColor=16181d" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-2ea44f?style=flat-square&labelColor=16181d" alt="Python 3.12 or newer">
</p>

<p align="center">
  <a href="#install"><b>Install</b></a> · <a href="#your-tools-and-mcp-tools-one-set-of-rules">How it works</a> · <a href="#how-it-differs">Compare</a> · <a href="docs/README.md">Docs</a> · <a href="README.zh-TW.md">繁體中文</a>
</p>

## Your tools and MCP tools, one set of rules

<p align="center">
  <img src="docs/media/readme-rules-en.gif" width="100%"
    alt="Three calls reach the same gate: the built-in read_file runs, your own refund_order asks you first, and crm:delete_customer from an MCP server is blocked">
</p>

**You are not asked every time.** Let the safe tools run, stop only the ones that matter, or pick a
ready-made mode: accept file edits, never ask, or plan only. A runtime you embed allows its tools
until you set a rule. [Set the rules](docs/guides/agent-tools-and-permissions.md)

## See everything it did

<p align="center">
  <img src="docs/media/readme-trace-en.gif" width="100%"
    alt="Events appear one by one, from user-input to tool-call-completed; the line approval-resolved, deny by the reviewer, is highlighted: who said no? You did">
</p>

Every run is one ordered stream of events: what was asked, which tool ran, who approved it and how
it ended. Show it in your own UI or send it to OpenTelemetry.
[Follow a run](docs/observability-debug.md)

## Pick up after a restart

<p align="center">
  <img src="docs/media/readme-resume-en.gif" width="100%"
    alt="A meeting room is booked, the program is killed, the conversation opens again from storage, and the request to make it one hour later still finds the right meeting">
</p>

Keep conversations in files, SQLite or Postgres. After a crash or a deployment, open one again and
go on. [Store conversations](docs/embedding-host.md)

## How it differs

| | **LoopPlane** | LangGraph / LangChain | OpenAI Agents SDK | Claude Agent SDK | Pydantic AI |
| --- | --- | --- | --- | --- | --- |
| Where tool approval is set | one policy for all tools | per tool name, in a middleware | per tool; local MCP servers have their own setting | rules, modes and a callback for all tools | per tool or toolset |
| The same policy covers MCP tools | yes | not stated | a separate setting | yes | yes, by wrapping the MCP toolset |
| Continue after a restart | files, SQLite, Postgres | SQLite, Postgres, MongoDB | SQLite, Redis, SQLAlchemy and others | local files, or your own store | you store the messages, or use a durable engine |
| Limit in USD | yes, checked after each turn ([limits](#known-limitations)) | not stated | not stated | yes, on an estimate | yes, best effort |
| Interfaces included | CLI, HTTP API, web, desktop | none seen | none seen | runs the Claude Code program | terminal and web chat |

<sub>Compared from each product's public documentation on 2026-12-31. "Not stated" and "none seen" mean the pages we read did not say. Corrections are welcome as an issue.</sub>

Pick LangGraph to draw the steps yourself, or the Claude Agent SDK for Claude Code's own behaviour.
Pick LoopPlane when **you** must own the policy, the record and the storage.

## Install

You need **Python 3.12 or newer**. LoopPlane is not on PyPI yet, so install it from GitHub:

```sh
pip install "loopplane[anthropic] @ git+https://github.com/norton77930/loopplane@v0.9.0"
```

Replace `anthropic` with `openai`, `gemini`, `web` or another [extra](docs/getting-started.md#extras).
To try the CLI without a key:

```sh
loopplane chat
```

In your own code:

```python
host = LoopPlaneHost(RuntimeConfig(
    model=model,                              # Anthropic, OpenAI, Gemini, OpenRouter, Ollama
    tools=(ToolSpec(SEND, send_email),),
    approval=ApprovalPolicy(default="ask"),
))
await host.run("Email everyone.", on_event, on_approval=ask)
```

The [complete program](docs/getting-started.md#see-the-gate-work) runs without a key. LoopPlane also
comes with a [CLI](docs/cli.md), an [HTTP API](docs/web-api-host.md), a [web UI](docs/web-frontend.md)
and a [desktop app](docs/desktop-gui.md).

## Known limitations

- **Tools are allowed by default** in a runtime you embed. Set an approval policy before you give it
  tools that change something.
- **A USD limit is not a hard stop.** It is checked after a turn, so each new message can still cost
  one more turn, and prompt-cache reads are priced wrongly
  ([#41](https://github.com/norton77930/loopplane/issues/41)). Set a limit at your provider too.
- **No packaged desktop download** yet; the app runs from the source.
- **Before 1.0**, a minor version can change the API. Read the [changelog](CHANGELOG.md) before you upgrade.

## Documentation

[Getting started](docs/getting-started.md) · [Capabilities](docs/capabilities.md) ·
[API reference](docs/api-reference.md) · [All guides](docs/README.md) · [Examples](examples/README.md)

## Contributing

Issues and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md); its hazard map
lists what looks wrong but is deliberate. [GOVERNANCE.md](GOVERNANCE.md) says who decides what.
Report a vulnerability privately, as [SECURITY.md](SECURITY.md) describes.

## License

[MIT](LICENSE)
