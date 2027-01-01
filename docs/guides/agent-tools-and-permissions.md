# Agent tools & permissions

**Covered units:** 033, 034, 036, 038, 039, 044, 045, 046, 047, 052, 054, 065, 066, 069.

What an agent can *do* in LoopPlane, and how you decide what it is allowed to do. This
guide is navigational: [`../capabilities.md`](../capabilities.md) and
[`../api-reference.md`](../api-reference.md) are the authorities — where they disagree with
this page, they win.

Two rules frame everything below:

- **Every tool call goes through the Tool Gateway.** Resolve → validate → hooks → decide →
  ask a person if needed → execute → normalize → size-manage. Nothing executes a tool outside it, so permission and
  governance have exactly one place to live.
- **Every capability here is additive and off unless you configure it.** An unset option
  leaves behavior byte-identical.

## The tool surface

The gateway-reachable tools are listed in full in
[`../capabilities.md`](../capabilities.md#internal-tools-and-model-providers). Grouped by
what they are for:

| Group | Tools | Unit |
| --- | --- | --- |
| Files | `read_file`, `write_file`, `edit_file`, `search_files`, `glob_files`, `grep` | 033 |
| Shell | `run_command` | core, sandboxable via 052 |
| Web | `web_fetch`, `web_search` | 034, 047 |
| Task state | `todo_write` | 044 |
| Notebooks | `notebook_edit` | 046 |
| Undo | `undo_file` | 054 |
| Interaction | `ask_user`, `exit_plan_mode` | core, 038 |
| Memory | `memory_write` | core |
| Uploads | `read_upload` | web/API host |
| Delegation | `spawn_subagent` | 043 (see the autonomy guide) |

File tools operate inside the run's working scope; `glob_files` and `grep` are read-only,
so they are cheap to allow even under a restrictive policy.

`grep` reads Python's regular-expression syntax but matches on an engine whose time grows
only with the size of the pattern times the length of the line. It has no look-around,
back-references, conditionals, possessive repeats or atomic groups, takes a pattern of at
most 4096 characters, and refuses one that large repeat counts make too big (such as
`.{0,10000}`). It leaves out a line that is too long for its pattern, and the result then
starts by naming such lines.
Without `(?a)`, `\b` and `\B` can differ from Python beside combining marks, joiners and a
few other characters.

### Web tools and network egress (034, 047)

Network access is **default-deny**. `web_fetch` and `web_search` only work when the host
opts in (`RuntimeConfig.allow_network`) and the network policy admits the target. A
keyless reference search provider ships with the runtime (`ReferenceSearchProvider`, 047)
so `web_search` is usable without signing up for anything; a host may inject its own
`SearchProvider` instead. Fetched responses are size-limited and normalized to readable
text, and failures surface as public-safe errors.

### Sandboxed command execution (052)

`run_command` runs through an injectable `CommandExecutor`. The default is the
unconfined host shell; a stop ends what the command started. Opting into
`LocalJailCommandExecutor` adds POSIX resource limits, an environment scrub, process-group
isolation, and a wall-clock timeout. It is POSIX-only (it raises on Windows).
`DockerCommandExecutor` is the opt-in container path: it needs `loopplane[docker]`,
a local image, and a daemon, and it does not fall back to the host. Network modes
other than none, syscall filters, and sandboxing tools other than `run_command`
stay out of scope; see
[`../capabilities.md`](../capabilities.md#scope-boundaries-out-of-scope--deferred).

### Undo (054)

When file snapshots are enabled, `undo_file` reverts a file to its pre-edit state. It is a
tool the model can call, so a bad edit is recoverable inside the run rather than only by
the human afterwards.

## Multimodal input (036, 069)

Content blocks extend what a turn can carry:

- **Images** (036) — `ImageBlock`, negotiated per provider through `accepts_media()`.
- **Documents / PDF** (069) — `DocumentBlock`, with native Anthropic and Gemini mappings
  (ADR 0011). An adapter without document support **fails before submission** rather than
  silently converting; that failure is the designed behavior, not a gap.

Structured output (045) is likewise a model-boundary capability — negotiated per provider,
not a gateway tool. See [`../model-providers.md`](../model-providers.md).

## Deciding what is allowed

Permission enforcement lives at the gateway's **decide** stage, and it is
**deny-wins**: if any decider says deny, the call is denied.

The approval comes last, on the input that will run. When a decider answers "ask", the
gateway first lets the tool check the call (`ToolPrecheck`), so a person is not asked about
a write outside the working scope or over a file that changed. A call is asked about once,
even when two deciders ask.

### Permission rule DSL (039)

A host supplies declarative rules — each one a tool name, an optional field match, and a
decision of `allow` / `deny` / `ask` — plus a default. `ask` reuses the existing approval
path, so a rule can route a specific call to a human without any new plumbing. Rules are
data, so they can come from configuration rather than code.

### Named permission modes (066)

`RuntimeConfig.permission_mode` expands one name into a preset rule set over that same
DSL: `acceptEdits`, `bypassPermissions`, `dontAsk`, `plan`. The default is `None`, which
is byte-identical to having no mode at all. Deny-wins still applies — a mode can never
override an explicit deny.

`dontAsk` **allows** what would have asked. Claude Code has a mode of the same name that
**refuses** it, so do not carry a setting over without checking it.

A fifth mode, `auto`, lets a second model answer. The next section describes it.

### Let a second model answer (`auto`)

With `permission_mode="auto"` a call that no rule covers goes to a model of your choice
before it goes to a person (ADR 0032). The model can allow the call or pass it on to the
person. It cannot deny one.

```python
RuntimeConfig(
    model=agent_model,
    permission_mode="auto",
    approval_model=approval_model,          # a ModelBoundary, like `model`
    approval_model_id="my-approval-model",  # its id in `pricing_table`
    approval_facts=("example.com is our own site",),
    permission_rules=PermissionRuleSet(
        rules=(
            PermissionRuleSpec(tool="send_email", decision="ask"),
            PermissionRuleSpec(
                # A pattern may match anywhere in the command, so close both ends.
                tool="run_command", match={"command": "^git status$"}, decision="allow"
            ),
        )
    ),
)
```

- The mode and `approval_model` need each other; one without the other is a `ConfigError`.
  To let a browser pick the mode for one run, list `"auto"` in `browser_permission_modes`.
  If a run of a host in `auto` picks another mode there, both count: a call that would ask in
  the other mode goes to the person, and planning still denies every change.
- `workspace_tools` has fixed rules and does not combine with any mode, this one included.

**This is not a security boundary.** A second model lowers the number of questions. It can
let through a call that goes too far, and text that the agent read may mislead both models.
Keep `deny` and `ask` rules, a sandbox and least privilege for whatever must not happen.
**The error rates have not been measured yet**, so there are no numbers to give you for any
model.

**What decides what:**

| Call | Answer |
| --- | --- |
| Your `deny` rules, and `default="deny"` in your rule set | denied, the model is not asked |
| Your `allow` rules | run, the model is not asked |
| Your `ask` rules, `ApprovalPolicy(ask=…)`, leaving plan mode | the person, never the model |
| The runtime's own tools that only read files, talk to the person or show the run's own notes, and loading a skill of the host | run, the model is not asked |
| Everything else: writes, commands, web tools, uploads, MCP tools and your own tools, also if they say that they only read | the model, then the person if it does not allow the call |

A name in `ApprovalPolicy(allow=…)` is not an allow rule for this mode. Write a
`permission_rules` entry for a tool that should not be judged. An allow rule for every tool,
or for every input of `run_command`, keeps those calls away from the model. Building the host
then logs a warning that names the rule, and the rule still holds. `ApprovalPolicy(default="ask")`
gives a warning too: it sends every tool that it does not name to the person, and the model is
never asked.

**What is sent to the provider of the approval model**, which may be a different company from
the agent's: everything the person wrote in the conversation, the names and inputs of the
earlier tool calls, the pending call, and your `approval_facts`. That includes file contents
that the agent writes. Not sent are the agent's own text, tool results, attachments and
summaries of older messages. If older messages were summarised, or older calls had to be left
out, the request says so. Put no secrets in the facts.

**What counts as the person's words.** Whatever your host submits as the prompt of a run does.
That includes text that a `user_prompt_submit` hook adds, and the repair prompts that
an engineering loop writes. Keep text from outside out of all three: the model takes it as what
the person wants.

**When the person is asked after all.** Besides the calls that the model passes on, this
happens after an error, after 30 seconds without an answer, after an answer in any other form
than the one asked for, when the call or the person's messages are too long to show in full,
and when a USD cap is used up. After 3 calls in a row, or 20 in one run, that the model did
not allow, it is not asked again in that run.

**When nobody is there to ask**, the call is refused. The agent gets a fixed sentence with the
reason, such as "this call goes further than what the person asked for", and none of the
model's own words.

**Cost and delay.** Each judged call waits for one more model request. Its tokens count
towards the same USD caps. Without a price for `approval_model_id` they do not count, and the
run says so in a warning. The budget state in the browser then shows as partly unpriced, and
the states of the limits as unknown. Judging does not take a turn at the platform-fairness gate.

**Child runs are not judged.** In subagents, swarm members, background and scheduled work the
same calls ask as before, and where nobody can answer they are refused. If the mode was only
picked for one run in the browser, child runs follow the settings of the host, as they do for
the other modes.

**Events.** When the model settles a call, `approval-resolved` arrives without an
`approval-requested` before it: `resolution_source` is `"model"`, `call_id` names the call and
`review_reason` holds a code from a fixed list. When the call is passed on to a person, the
usual pair arrives instead. `decision` `"deny"` means that nobody was there to decide. The model
may not have been asked at all, for example when a USD cap was used up; the code says why.

### Plan mode (038)

Plan mode makes the agent read-only until a human approves a plan: the agent investigates,
calls `exit_plan_mode` with its proposed plan, and only after approval does the mutating
work begin. It is implemented as a decide-stage policy plus one tool, reusing the approval
boundary rather than adding a second control path.

## Slash commands (065)

`/cost`, `/model`, `/memory`, and `/compact` are answered by the **host** — the CLI REPL
intercepts them, and the web host exposes `POST /v1/commands` — without a model round-trip.
They are host UX, deliberately outside the Tool Gateway and the Event Bus: a slash command
is not a tool call and never appears as one. `/compact` answers with how many messages
became how many.

## Putting it together

A typical governed configuration:

1. Register the tool adapters you want (`InternalToolAdapter`, `WebToolAdapter`, …).
2. Pick a starting posture with `permission_mode`, then narrow it with explicit
   `permission_rules` for the calls you care about.
3. Leave `allow_network` off unless the agent genuinely needs the web.
4. Turn on plan mode for tasks where you want to see the plan before anything is written.
5. Add `LocalJailCommandExecutor` on POSIX hosts if `run_command` is exposed at all.
   `DockerCommandExecutor` is the opt-in alternative when a local image is available.

## Where to go next

- [Sandbox, policy & governance](../sandbox-policy-governance.md) — the decider system
  itself (unit 009).
- [Advanced tool gateway](../tool-gateway-advanced.md) — discovery, catalogs, manifests
  (unit 008).
- [Human review](../human-review.md) — review workflows over the approval boundary.
- [Cost governance](cost-governance.md) — budget caps that also participate in the decide
  stage.
- [`../api-reference.md`](../api-reference.md) — the exact public names and signatures.
