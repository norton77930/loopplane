# Embedding LoopPlane: the host interface

Phase 2 adds a thin **host-integration layer** over the
[runtime foundation](./quickstart.md): you describe a run in one configuration
object, hand it to `LoopPlaneHost`, and the host assembles and drives the
Phase-1 runtime for you — no hand-wiring of the controller, gateway, stores, or
event sink. The host layer adds **no runtime internals of its own**; for what
each runtime component does and owns, see the Phase-1 quickstart and the
`001-loopplane-runtime-foundation` boundary table.

## A first embedded run

The scripted model ships with the runtime, so the whole path runs without any
provider credentials:

```python
import anyio

from loopplane.host import LoopPlaneHost, RuntimeConfig, ToolSpec
from loopplane.model import (
    ScriptedModel, ScriptedTurn, TextBlock, TextIncrement,
    ToolCallRequest, ToolDescriptor,
)

ECHO = ToolDescriptor(
    name="echo",
    description="Echo the given text back.",
    input_schema={
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": False,
    },
)


async def echo(call_input, context):
    return [TextBlock(text=str(call_input["text"]))]


async def main() -> None:
    model = ScriptedModel(
        script=[
            ScriptedTurn(
                increments=[
                    TextIncrement(text="Let me echo that."),
                    ToolCallRequest(call_id="c1", tool_name="echo",
                                    input={"text": "hello"}),
                ],
                stop_reason="tool-use",
            ),
            ScriptedTurn(increments=[TextIncrement(text="The tool said: hello")]),
        ],
        context_capacity=100_000,
    )

    host = LoopPlaneHost(
        RuntimeConfig(model=model, tools=(ToolSpec(ECHO, echo),))
    )

    async def on_event(event) -> None:
        print(f"{event.sequence:>3}  {event.type}")

    outcome = await host.run("please echo hello", on_event)
    print("ended:", outcome.termination_reason)


anyio.run(main)
```

`outcome` is a `RunOutcome` carrying the `session_id`, the `termination_reason`,
the number of turns, and a point-in-time `history` snapshot.

A runnable version of this is in
[`examples/host_quickstart.py`](../examples/host_quickstart.py) (also a smoke
runner: `python examples/host_quickstart.py [text|tool|durable]`). It is
developer-focused and intentionally minimal — not a product CLI.

## What the configuration selects

`RuntimeConfig` is a plain, public-safe object. Only `model` is required; every
optional subsystem defaults to off, so an otherwise-empty config behaves exactly
like the bare runtime loop.

| Field | Selects |
|---|---|
| `model` | The model provider (e.g. `ScriptedModel`, or your own boundary). **Credentials live in this object or your environment — never in the config.** |
| `tools` | Internal tools (`ToolSpec(descriptor, handler)`) registered into the Tool Gateway. |
| `tool_adapters` | Pre-built adapters (e.g. an MCP adapter) registered into the gateway. |
| `approval` | `ApprovalPolicy(allow=…, deny=…, ask=…)` per tool; enforcement stays in the Phase-1 Human Approval boundary. |
| `permission_mode`, `permission_rules` | How calls are decided without a handler for each one. With `permission_mode="auto"`, `approval_model` names a second model that may answer first; see [the guide](guides/agent-tools-and-permissions.md#let-a-second-model-answer-auto) (off by default). |
| `workspace_tools` | `WorkspaceToolsConfig()` from `loopplane.host.config` — a fixed set of file tools for a session opened with `workspace_bound=True`, confined to its `working_scope`. Reading does not ask; write and edit do (off by default). |
| `storage` | `StorageConfig(root=…)` — durable checkpoints **and** artifact offload, wired together automatically. |
| `memory`, `skills` | Optional memory entries and skill packages (off by default). |
| `observability` | The metadata-only telemetry overlay (off by default; requires the `otel` extra). |

A config can also be built from a plain mapping with
`RuntimeConfig.from_mapping({...})`; object-typed collaborators (the model,
handlers, adapters) pass through, scalar selections are coerced. No
configuration-file format is part of this phase.

Invalid configurations fail fast at construction — a missing model, duplicate
tool names, an approval policy naming an unregistered tool, or a selected
capability that is not installed all raise `ConfigError` before any run starts.

## Durable sessions

```python
from pathlib import Path
from loopplane.host import LoopPlaneHost, RuntimeConfig, StorageConfig

host = LoopPlaneHost(
    RuntimeConfig(model=model, tools=(ToolSpec(ECHO, echo),),
                  storage=StorageConfig(root=Path("./loopplane-data")))
)
outcome = await host.run("do durable work", on_event)

# Later, a fresh host over the same storage rebuilds the session from records:
reopened = LoopPlaneHost(
    RuntimeConfig(model=model, storage=StorageConfig(root=Path("./loopplane-data")))
)
await reopened.resume(outcome.session_id)
```

The `sequence` of the events has no gap while a session stays open. A resumed session goes
on at a much higher number, so the order holds over all openings, but the numbers are not
consecutive (ADR 0029).

Oversized tool outputs are offloaded to artifacts automatically; the tool result
carries a bounded preview plus a stable reference, and the full content is
retrievable with `host.retrieve_artifact(session_id, reference)`.

## Events, approvals, and the interactive round-trip

`on_event` receives every normalized runtime event in order; a consumer that
raises is isolated and recorded, never corrupting the run. To govern tools,
supply an approval handler:

```python
from loopplane.host import ApprovalDecision, ApprovalPolicy, RuntimeConfig

config = RuntimeConfig(model=model, tools=(ToolSpec(ECHO, echo),),
                       approval=ApprovalPolicy(ask=frozenset({"echo"})))

async def approve(request):
    return ApprovalDecision(allow=True)          # or allow=False to deny

outcome = await host.run("echo please", on_event, on_approval=approve)
```

`allow` must be `True` or `False`. A handler that raises, returns nothing or answers with
another type refuses that one call, and the run goes on.

The handler is asked last, about the input that will run: a call that a rule denies, or
that a built-in file tool would refuse anyway (outside the working scope, a file changed
since it was read), ends with its reason and no request. An adapter of your own gets the
same by implementing the optional `ToolPrecheck` protocol from `loopplane.gateway` (an
`async def precheck`); keep every check in `invoke` too, because the file can change while
the person decides. When a hook changed the input, the request carries all of it in
`effective_input`.

For an interactive loop, open a session and drive the round-trip directly:

```python
async with host.session(on_event) as session:
    await session.submit("hello")
    session.cancel()                              # ends the run "cancelled"
    # session.answer_approval(request_id, allow=True)
    # session.answer_question(request_id, ["yes"])
```

### Let a session change files without asking each time

With `workspace_tools`, every write and edit asks. If your users find that too often, turn on
one option (ADR 0031):

```python
from loopplane.host.config import WorkspaceToolsConfig

config = RuntimeConfig(model=model,
                       workspace_tools=WorkspaceToolsConfig(file_change_grant=True))
```

The option gives nothing by itself. A person gives the permission by allowing a write or an
edit with `session.answer_approval(request_id, allow=True, scope="session")`. Later writes and
edits of that open session then run without a request.

- Offer that choice only when the `approval-requested` event has `session_grant_offered` set to
  true. It is false for a file that may run by itself (a dot folder such as `.git`,
  `package.json`, `Jenkinsfile`, `azure-pipelines.yml`): such a file asks every time, and an
  answer for it covers that one request.
- `file_changes_granted` on `approval-resolved` says whether the permission is on. Show that,
  and do not work it out from the answer.
- `session.revoke_file_change_grant()` takes it back, also during a run. The next change that
  is decided asks again.
- It is kept in memory and ends when the session is closed or resumed. To resume an open
  session for its next message and keep the permission, name the session it follows on from:
  `host.resume_session(session_id, on_event, working_scope=folder, workspace_bound=True,
  continues=session)`. This closes `session`, and the new one takes its place. The permission
  goes along only if both are bound to the same folder on disk; `file_changes_granted` on the
  new session says whether it did. The call raises `ValueError` when `session` is not the open
  session of that conversation, and `RunActiveError` during a run. It then changes nothing.

With the option off, both event fields are null and every change asks, whatever `scope` an
answer has.

## Phase boundary

This layer **composes** the Phase-1 runtime through its public surface and
re-implements none of it. Anything beyond host integration — a web/desktop/CLI
product, a scheduler, validator, evaluator, or any loop-automation — is out of
scope for this phase and belongs to a future-phase specification.
