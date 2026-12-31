# Real-Model Validation Procedure

The automated suite runs entirely against the scripted model substitute; at
least one real model integration is validated **manually, outside CI** (spec
Assumptions). This document is that procedure. It is provider-neutral:
any model whose API streams text and tool calls can sit behind the boundary.

Credentials live in environment variables only — never in code, config, or
this repository.

## 1. Implement the model boundary

Write an adapter satisfying `loopplane.model.ModelBoundary`
(contracts/model-boundary.md):

| Boundary obligation | Your adapter maps it from |
|---|---|
| `stream_turn(request)` yields `TextIncrement` | provider streaming text deltas |
| … yields `ReasoningIncrement` | provider reasoning/thinking deltas, when exposed |
| … yields `ToolCallRequest(call_id, tool_name, input)` | provider tool-use blocks; pass the input through raw — the Gateway validates it |
| … sets `ToolCallRequest.input_incomplete` | arguments that did not arrive whole (cut off, or not an object); send `input` empty and the Gateway refuses the call |
| … ends with `TurnEnd(stop_reason, usage)` | provider stop reason + token usage (input, output, cached, cache write, reasoning). `input_tokens` must include `cached_tokens` and `cache_write_tokens`; add them if your provider reports them apart |
| … sets `TurnEnd.finish` | `output-limit` when the reply was cut at the output limit, `context-too-long` when it was cut because the context window filled up, `declined` when the model or its safety filter declined; otherwise leave it unset |
| `context_capacity()` | the model's context window size |
| raise `ContextOverflowError` | the provider's context-too-long error, so the loop can compact and retry exactly once |
| raise `ModelFailure(..., cause=...)` | a failure you recognize, such as a rejected key or a rate limit (`ModelFailureCause` lists the codes; any other value ends the run with no cause); the message and the cause carry no provider text |
| any other failure | let it propagate; the loop terminates the run as `unrecoverable-error` with no cause |

Build the request from `ModelRequest`: `context` is a list of role+blocks
messages (text, tool-call, tool-result, summary-marker blocks), `tools` are
the Gateway-registered descriptors (name, description, JSON Schema).

## 2. Run the validation script

Assemble exactly the quickstart harness (docs/quickstart.md) with your
adapter in place of `ScriptedModel`, the baseline internal tools registered
(`loopplane.tools.InternalToolAdapter`), and a working directory you can
inspect.

## 3. Checklist

Record pass/fail for each scenario. Every assertion below is about the
**normalized event stream**, so a passing run looks identical in shape to
the scripted golden runs.

| # | Scenario | Expected |
|---|---|---|
| 1 | Plain prompt ("say hello") | `user-input` → `assistant-output-increment`(s) → `turn-completed` with non-zero usage → `run-terminated` reason `natural-completion`; history = user + assistant |
| 2 | Tool-using prompt ("read file X and summarize it") | `tool-call-started`/`tool-call-completed` pair between two turns; coherent four-entry history |
| 3 | Unknown tool (prompt the model to call a tool you did not register, or script the request) | error-marked result with category `unknown-tool`; the run continues |
| 4 | Mid-stream cancel (call `controller.cancel(session_id)` while output streams) | run ends promptly with reason `cancelled`, no exception to the caller, partial output retained |
| 5 | Turn budget (create the session with `turn_budget=1` and a tool-hungry prompt) | reason `turn-budget-exhausted` after exactly one turn |
| 6 | (If memory/skills enabled) durable records stay verbatim | the checkpoint `user-input` records contain exactly what was typed — no injected content |

## 4. Record the result

Note the model identifier, date, and checklist outcomes in your validation
log (kept outside this repository if it names internal systems). The
integration is considered validated when scenarios 1–4 pass.

## 5. Per-provider opt-in live checks

The bundled adapters each ship an **opt-in, secret-gated** live smoke test in
`tests/live/test_live_models.py`. Each is skipped unless its provider API key and
an explicit model name are set in the environment, and all are excluded from the
default gates (no `secrets.` reference in CI):

| Provider | Env vars |
|---|---|
| Anthropic | `ANTHROPIC_API_KEY` + `LOOPPLANE_ANTHROPIC_MODEL` |
| OpenAI | `OPENAI_API_KEY` + `LOOPPLANE_OPENAI_MODEL` |
| Gemini (native) | `GEMINI_API_KEY` + `LOOPPLANE_GEMINI_MODEL` |

Run one, e.g.:

```powershell
$env:GEMINI_API_KEY="..."; $env:LOOPPLANE_GEMINI_MODEL="gemini-2.5-flash"; uv run pytest tests/live -q
```

### Prompt-cache savings (opt-in observation, spec 040)

Prompt caching is observable through the existing usage — no extra harness. The
Anthropic adapter attaches explicit cache breakpoints to the stable request
prefix by default (`AnthropicConfig.prompt_caching`, default `True`); OpenAI /
OpenRouter / Ollama cache automatically with no request change. To watch a real
cache hit, run a provider's opt-in live turn twice with the **same** large
leading prefix (tools + first turn ≥ the model's ~4096-token minimum on Opus
4.x) and inspect `TurnEnd.usage.cached_tokens` — it is `0` on the first
(cache-writing) turn and rises on the second (cache-reading) turn. This is an
opt-in observation only; the default gates remain fully offline and assert
breakpoint placement / byte-identity, not live savings.
