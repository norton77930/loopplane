# The `loopplane` CLI

`loopplane.cli` (units 017 and 079) is a thin terminal host over the public Host
Application Interface. After `pip install loopplane` the `loopplane` command runs the
agent from your shell, rendering each run from the **normalized event stream**. It is
**credential-free by default** (a built-in demo model, no network), executes no tool
itself, and is additive — installing without invoking it changes nothing.

## Commands

```sh
loopplane run "summarize the plan"        # one-shot: render the response + outcome, exit
loopplane chat                            # interactive: one continuing conversation
loopplane --store ./sessions sessions     # list durable conversations
loopplane --store ./sessions resume <id>  # pick one up and keep talking
loopplane remote --url https://host       # drive an agent on a remote server
loopplane --help
```

`python -m loopplane.cli` is the same command, for a shell where `loopplane` is
not on the path.

`run` exits 0 when the run completed, 1 when it did not (it ended for any reason
other than natural completion, or its reply was cut off or declined, or it did not
match `--output-schema`), 2 on a usage
error, and 130 when `Ctrl-C` stopped it. `resume` and `remote` exit 1 when they cannot do their work (no store,
unreachable server, rejected credential); how a turn ended does not change the exit
code of `chat`, `resume` or `remote`.

## Limiting turns

```sh
loopplane run --max-turns 5 "tidy the notes folder"
```

`--max-turns N` (on `run`, `chat` and `resume`) is the most model turns each message
may use; without it there is no limit. A run that has used them and still has tool
results to answer ends `turn-budget-exhausted` and says how to go on; one that
finishes on its last turn ends normally. It does not count the turns of subagents or
other child runs, and it is not stored with the conversation: give it again when you
`resume`.

A US dollar cap is not a CLI option: it needs a pricing table, and a monthly cap also
needs a ledger, so both stay settings of a host in code.

## An answer for a script

```sh
loopplane run --output-schema answer.schema.json "which file is largest?" > answer.json
```

`--output-schema FILE` (on `run`) takes a UTF-8 file holding one JSON Schema object,
for a model that supports structured output (the OpenAI adapter does; the Anthropic
and Gemini adapters do not yet). Standard output gets the answer and nothing else,
and only when the run exits 0; tool markers, the `[run ...]` line and errors go to
standard error. An answer that does not match is shown there too, and a run whose
last turn gave no text has no answer; both exit 1. A file or a model that cannot be
used is one line on standard error and exit 2, before the model is asked. A character
that the output's encoding cannot hold is written as a JSON escape. `resume` has no
`--output-schema`.

## Interactive conversations

`chat` and `resume` hold **one** conversation: every line you type is a turn in it, so
the agent carries earlier turns forward. `quit`, `exit`, or end of input closes it.
`resume` first says which conversation it opened: its id, its name and its number of
messages.

While a turn is running, `Ctrl-C` **cancels that turn** and returns you to the prompt
with the conversation intact. No more of the reply is shown from then on; the prompt
returns once the runtime has stopped the turn, which does not wait for the model to send
more. A tool call that was stopped shows as `cancelled`. At an idle prompt, `Ctrl-C` ends the conversation, as it
always has.

### Approvals and questions

When the agent asks permission to use a tool, the request appears in the terminal and
your next line answers it:

```
[approve] read_file  [y/n/a/never]
  y = yes, n = no, a = always, never = never; a and never last until this conversation ends
```

The second line is shown with the first request of a conversation only.

| Answer | Meaning |
| --- | --- |
| `y` / `yes` | allow, this request only |
| `n` / `no` | deny, this request only |
| `a` / `always` | allow for the rest of the conversation |
| `never` | deny for the rest of the conversation |
| anything else | deny this request (the safe default) |

A question from the agent shows its text and options; your next line is the answer.
A question without options says `(type your answer and press Enter)`.
Leaving with a request pending never strands the run — pending approvals deny and
pending questions cancel.

## Commands inside a conversation

A line starting with `/` is answered by the host, never sent to the model. The same
commands behave identically here, in the web/API host, and in the desktop composer,
because all three share one definition.

In the terminal, an unknown command also says what to do next:
`unknown command: /xyz (/help lists the commands)`. `/quit` and `/exit` are not
commands; type `quit` or `exit` to leave:
`unknown command: /quit (type quit to leave, /help for the commands)`.

| Command | What it shows | Available remotely |
| --- | --- | --- |
| `/help` | the commands available where you are | yes |
| `/cost` | this conversation's and this month's spend | yes |
| `/model` | the models the host advertises | yes |
| `/memory [query]` | matching memory entries | yes |
| `/sessions` | your own conversations | yes |
| `/permission` | the current permission and plan posture | yes |
| `/history` | this conversation's shape (role + block count) | yes |
| `/compact` | compact this conversation's history | **no** |

`/compact` is the only command that changes anything, and its effect cannot be
verified from a remote view (history crosses the wire as metadata only), so it is
refused over a remote connection — before anything is sent.

## Driving a remote agent

```sh
export LOOPPLANE_TOKEN="..."
loopplane remote --url https://your-loopplane-host
loopplane remote --url https://your-loopplane-host --session <id>   # attach
```

The terminal becomes a client of an existing LoopPlane web/API host: it opens a
conversation (or attaches to one you already own), streams it, answers its approvals
and questions, and interrupts it — with the same rendering and the same input grammar
as a local conversation.

Some things are worth knowing:

- **Interrupting remotely ends the live connection.** That is the server's existing
  behavior, not something the terminal chooses. The conversation itself survives: it
  stays listed and its history stays available.
- **A dropped stream reconnects on its own**, resuming from the last event you saw, so
  nothing is repeated and nothing is missed. Attempts are spaced and bounded; after a
  few failures it stops and says so. (If the server keeps no replay buffer it sends no
  event ids, and a reconnect then resumes from wherever the server chooses — the
  no-loss guarantee is the server's, and it depends on the server's configuration.)
  If your message's own request was cut off as well after part of the answer arrived, the
  terminal waits for the turn to end as long as something new keeps coming. The first
  time nothing new comes for 5 seconds, it says so and how long it still waits. After about
  100 seconds without news it ends and shows the command to look at the conversation again,
  because the turn may still be running. The time you take to answer an approval or a
  question does not count.
- **An answer that cannot be sent is asked for again**, three times at most. Then the
  terminal ends and says why.
- **A turn takes as long as it takes.** There is no read deadline on a turn, so a long
  model call will not be mistaken for a lost connection. Connecting still fails fast.

If the server publishes its API under something other than `/v1`, pass the prefix when
building the endpoint programmatically; the `remote` subcommand assumes the default.

The credential comes only from `--token` or `LOOPPLANE_TOKEN`, is held in memory, and
never appears in any output — including failures. Remote operation needs the optional
`net` extra (`pip install "loopplane[net]"`); without it, remote says what is missing
and every other command keeps working.

## Rendering

The CLI prints only public-safe metadata and assistant text: assistant output, a
`[tool <name>] <outcome>` marker (never raw tool I/O; see below), approval and question prompts
carrying only what you need to decide, and a final `[run <reason>, <n> turn(s)]`. No
secret, private path, or raw exception appears — on either the local or the remote
path.

A failed tool says why in a fixed phrase after the outcome, for example
`[tool run_command] failure: exit code 3` or
`[tool read_file] failure: the path is outside the working folder`. A call that was not
allowed names what to change: `a permission rule did not allow it`, `a hook did not allow
it`, `plan mode allows only tools that read` or `network access is turned off`. When the
event does not say what refused it, the phrase is only `it was not allowed`. The tool's own
error text is not shown, because it can quote a path or a command's output. An output
that was cut for the model says so: `[tool read_file] success: output cut, the model
got 65,536 of 70,000 bytes`. A plan that you turned down ends as
`[tool exit_plan_mode] not approved, still in plan mode`. A search that ran and matched
nothing ends as `[tool web_search] nothing found`; `grep`, `search_files` and `glob_files`
do the same.

When the runtime knows why a run ended, one sentence follows that line with what
happened and what to do next, for example a rejected key, a busy provider, a lost
connection or a reply cut off at the output limit (ADR 0026). A run that used up its
turns says so too. The sentence is the CLI's own; no provider text is shown.

## Using a real model

By default the CLI uses a built-in demo model that runs offline. To use a real model,
point `LOOPPLANE_MODEL` at an importable `module:function` that builds a
`loopplane.model.ModelBoundary`, and keep your credentials in the environment (read by
your builder, never by the CLI):

```sh
export LOOPPLANE_MODEL="my_providers:build_anthropic"
export ANTHROPIC_API_KEY="..."
loopplane run "hello"
```

With no `LOOPPLANE_MODEL` (or a blank one) the CLI uses the demo model. If
`LOOPPLANE_MODEL` is set but no model can be built from it — not `module:function`
form, a module that cannot be imported, a missing builder, a builder that raises, or
one that does not return a `ModelBoundary` — the CLI prints which setting failed and
why, runs nothing, and exits with status 2; it never answers with the demo model in
its place. The message names the value you set and a fixed reason, never the
builder's own error text, so it cannot echo a credential.

## Programmatic core

The CLI's core (`run_once`, `chat_loop`, `resume_loop`, `remote_loop`, `EventRenderer`,
`LineSource`, `select_model`, `dispatch`) is importable and credential-free; see
[`examples/cli_quickstart.py`](../examples/cli_quickstart.py).
