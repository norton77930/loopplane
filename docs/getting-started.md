# Getting started with LoopPlane

LoopPlane is an embeddable agent-harness runtime: you bring a model and a host
process; LoopPlane drives the conversation loop, governs every tool call through
one gateway, emits a normalized event stream, and (optionally) persists sessions.
This page gets you installed and running, then points to the deeper guides.

## Install

LoopPlane targets **Python 3.12+**. From a clone of the repository:

```sh
pip install .            # core: anyio + pydantic + jsonschema
pip install ".[web]"     # + the web/API host (FastAPI)
```

For development (the test toolchain — ruff, mypy, pytest), use uv:

```sh
uv sync
```

LoopPlane is not on a public package index yet, so the clone above is the
install path today; index install is the intended primary path and becomes
`pip install loopplane` with no other change once the first publish happens. The
extras are listed [below](#extras).

## Extras

The base install is deliberately small — anyio, pydantic, jsonschema. Everything
else is an optional extra:

| Extra | Pulls in | Install it for |
| --- | --- | --- |
| `anthropic` | Anthropic SDK | Claude models |
| `openai` | OpenAI SDK | OpenAI, OpenRouter, Ollama, and any OpenAI-compatible endpoint |
| `gemini` | Google GenAI SDK | native Gemini models |
| `web` | FastAPI | the Python web/API host (REST + SSE + WebSocket); the SPA is built separately under `apps/web` |
| `mcp` | MCP SDK | MCP servers and MCP resources |
| `net` | httpx | `web_fetch` / `web_search` (still default-deny until enabled) |
| `oauth` | PyJWT + httpx | OAuth / JWT / JWKS principal verification |
| `postgres` | psycopg | Postgres checkpoint, ledger, and event-replay backends |
| `otel` | OpenTelemetry API | OpenTelemetry observability export |
| `docker` | Docker SDK | the opt-in container command sandbox for `run_command` |
| `all` | every extra above | trying LoopPlane out, or a deployment that genuinely wants the lot |

`all` is a convenience alias, not a recommendation — it pulls in every SDK above, including
psycopg and three model vendors. Prefer naming what you need. Combine extras freely, for example:

```sh
pip install ".[anthropic]"                        # local CLI against Claude
pip install ".[web,openai]"                       # single-node web service
pip install ".[web,anthropic,postgres,oauth]"     # multi-tenant deployment
pip install ".[web,anthropic,mcp,net,postgres,oauth,otel]"   # everything server-side
```

## Smallest end-to-end run

A deterministic scripted model ships with the runtime, so a full loop runs with
**no provider credentials and no network**. The smallest host-driven run is
`examples/host_quickstart.py`:

```sh
python examples/host_quickstart.py
```

To drive the loop-engineering entry point (`run_loop`) instead, see
`examples/loop_quickstart.py`. The full catalog is the
[examples index](../examples/README.md).

## See the gate work

The agent wants to email everyone. Your code says no, and the tool never runs. A scripted
model stands in for the real one, so this needs no API key.

```python
import anyio

from loopplane.host import (
    ApprovalDecision, ApprovalPolicy, LoopPlaneHost, RuntimeConfig, ToolSpec,
)
from loopplane.model import (
    ScriptedModel, ScriptedTurn, TextBlock, TextIncrement, ToolCallRequest, ToolDescriptor,
)

SEND = ToolDescriptor(
    name="send_email",
    description="Send an email.",
    input_schema={"type": "object", "properties": {"to": {"type": "string"}}},
)

async def send_email(call_input, context):
    return [TextBlock(text=f"sent to {call_input['to']}")]

# Stands in for a real model, so this runs without a key.
model = ScriptedModel(context_capacity=100_000, script=[
    ScriptedTurn(stop_reason="tool-use", increments=[
        ToolCallRequest(call_id="1", tool_name="send_email", input={"to": "everyone"}),
    ]),
    ScriptedTurn(increments=[TextIncrement(text="I was not allowed to send it.")]),
])

async def ask(request):
    print("asked:", request.tool_name, request.input_summary)
    return ApprovalDecision(allow=False)     # your own UI answers here

async def on_event(event):
    print(event.sequence, event.type)

async def main():
    host = LoopPlaneHost(RuntimeConfig(
        model=model,
        tools=(ToolSpec(SEND, send_email),),
        approval=ApprovalPolicy(default="ask"),   # without this line, tools are allowed
    ))
    await host.run("Email everyone.", on_event, on_approval=ask)

anyio.run(main)
```

```text
1 user-input
2 turn-completed
3 tool-call-started
4 approval-requested
asked: send_email to='everyone'
5 approval-resolved
6 tool-call-completed
7 assistant-output-increment
8 turn-completed
9 run-terminated
```

Without the `approval` line the tool is allowed: a runtime you embed asks only when its policy
says so. See [governance](sandbox-policy-governance.md) and [human review](human-review.md).

## Run the quality gates locally

The same gates CI runs:

```sh
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest
```

## Where to go next

- The runtime foundation, hands-on — [Embedding quickstart](./quickstart.md).
- Embedding via the host interface — [Host interface](./embedding-host.md).
- The full public surface — [API reference](./api-reference.md).
- Every guide — the [documentation index](./README.md).

The additive layers each have their own guide (loop engineering, scheduling,
validator/evaluator packs, human review, memory recall, the advanced tool
gateway, governance, observability, the web/API host, the studio host, and
multi-agent orchestration); all are linked from the documentation index.
