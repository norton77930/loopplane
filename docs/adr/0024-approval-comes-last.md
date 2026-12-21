# ADR 0024: The approval comes last, on the input that will run

- **Status**: **Accepted** (2026-12-22) — the maintainer chose the direction
  (hooks and a tool precheck run before the approval) and then authorized the
  implementation as recommended here, before any code changed.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: Supersedes unit 015 FR-012 and its research
  note R3, which require the before-tool hook to fire after the approval. It
  also amends these texts of Verified units, which are not edited, so this ADR
  is the record (issue #35): the stage list and the three-capability adapter
  text in 001's `tool-gateway.md`; who escalates an "ask" in 001's
  `approval.md`; "all must allow to allow" in 009's `policies.md`; and 039's
  "no new verdict type". The architecture boundary document (G1 and the
  tool-gateway rules) is updated with the implementation.
- **Related**: Constitution **IV** (boundary clarity), **V** (gateway
  chokepoint), **VI** (event bus), **VII** (public-safe failures), **X** (tests
  and rollback); boundary rule **G5** (defaults). Units **001**, **009**,
  **015**, **038**, **039**, **095**. ADR **0023**. Issues **#44** and **#45**.

## Context

A person is asked to approve a call, says yes, and the call is then refused
(#44). Or the person approves one input and a hook has another one written
(#45). There are four causes:

1. **The hook runs after the approval.** The gateway decides on the model's
   input, then `before_tool_use` may replace it. The permission rules never see
   the replacement either: a rule that denies a path does not stop a hook from
   rewriting an allowed path to the denied one.
2. **The tool's own checks run at execution.** The working-scope check and the
   stale-write guard live in the built-in tools' `invoke`. The gateway has no
   way to ask for them earlier.
3. **The question is asked inside a policy.** `HumanApproval` and the rule
   language both deny and ask in one call, and `all_of` runs policies in order.
   An earlier policy can therefore ask before a later one denies. This is the
   plan-mode case of #44. No fixed order of the policies solves it, because
   more than one of them can do both.
4. **The approval view does not read the approval request's input.** The web
   and desktop dialog prefers the input on `tool-call-started`, because the
   request's summary is cut at 200 characters. That event is emitted before the
   hook runs. Changing the order alone would leave the wrong input on screen.

## Decision

- **D1 — New order.** Resolve, validate, refuse a workspace-bound-only tool on
  an unbound run, **before-tool hook**, validate again if the input changed,
  **policy**, **reviewer check**, **tool precheck**, **approval**, execute. The
  last three before execution run only when the policy's answer is "ask". With
  no reviewer attached the call is denied with the verdict's reason and no
  precheck runs, so the refusal tells the model nothing about the files.
  Everything from the policy on sees the input that will run.
- **D2 — A policy says "ask"; the gateway asks.** A new verdict, `PolicyAsk`,
  replaces the direct approval request in `HumanApproval` and in the rule
  language. `all_of` evaluates every policy until one denies: any deny wins,
  otherwise any ask wins, otherwise allow. The gateway then sends one approval
  request. A stateful policy is still evaluated once per call. The reviewer
  check, the request, the input summary and the session memory stay in one
  function of `loopplane.approval`; the gateway only orders the stages.
- **D3 — Code that does not know "ask" denies.** `PolicyAsk` is a subtype of
  `PolicyDeny`, and its reason is that policy's existing "no reviewer"
  sentence. When several policies ask, the first one's reason is used. An
  embedder's own combinator that only tests for a deny refuses the call instead
  of running it unapproved. `denied_reason` carries the policy's existing sentence
  for a reviewer who says no without a reason. The verdict also carries whether a
  session-scoped
  answer is remembered: yes for `HumanApproval`, no for the rule language, as
  today. When several ask, it is remembered if any of them remembers.
- **D4 — An optional precheck, outside the adapter protocol.** An adapter may
  offer `precheck(name, call_input, context)`, which returns nothing or an
  `ErrorOutput`. It is a separate protocol; `ToolAdapter` keeps its three
  methods, so existing adapters stay valid. A precheck changes nothing, asks
  nothing, and only the gateway calls it. It has its own time limit of the same
  length as the call's, because the wait for the person lies between the two,
  and the run's cancellation stops it. A refusal, an exception or a timeout is
  handled exactly like the same outcome of `invoke`: same category and reason,
  `after_tool_failure` fires, and nobody is asked. A denial by a policy or a
  person fires no after-hook, as today. An adapter that wraps another one
  passes the precheck through behind the same allowlist as `invoke`.
- **D5 — The first prechecks.** `write_file`, `edit_file` and `notebook_edit`:
  the checks each already makes before it writes, such as path scope and the
  stale guard. `read_file`, `search_files`, `glob_files`, `grep` and
  `undo_file`: path scope only; the precheck of `undo_file` does not consume a
  snapshot. `invoke` and the precheck call the same function, so there is one
  definition of each check.
- **D6 — Execution checks again.** `invoke` keeps every check. A file can
  change while the person decides, so a refusal after a yes remains possible
  and correct. The precheck saves a wasted question; it is not a safety
  control.
- **D7 — The request carries the changed input.** `approval-requested` gains
  one optional field, `effective_input`. It is set only when a hook changed the
  input and is null otherwise, like the other optional payload fields.
  `input_summary` is built from the same input. The web and desktop dialog and
  that call's tool row prefer the new field. This is additive within event
  schema version 1. It changes the web contract's generated types; the
  remote CLI, the third consumer of that contract, ignores it.

## Alternatives rejected

- **Keep the order; explain the refusal better and add the event field.**
  Smallest change, but the person still answers a question whose answer cannot
  matter, and permission rules still do not see a hook's input.
- **Ask again when a hook changes the input.** Two questions for one call, and
  #44 stays as it is.
- **Run the policy both before and after the hook.** It keeps 015 FR-012, but
  budget and quota policies count a call each time they are evaluated.
- **Only reorder the policies.** See cause 3.
- **Run the precheck before the policy.** Simpler, but a call the policy denies
  would first tell the model whether a file exists or has changed.
- **Put the new order behind a setting.** Two orders in the security path would
  both need tests and documentation, and the default would keep both defects.
- **Emit `tool-call-started` after the hook.** It would correct the input
  everywhere, but it delays the event behind host code, and in a parallel batch
  every hook would have to finish before the first event.

## Consequences

- **No opt-in flag.** The new order applies to every host. A run with no hook
  and no asking policy behaves as before.
- **Rollback.** Reverting the change is enough. No checkpoint or stored state
  changes, and an older client ignores `effective_input`.
- **Asking needs the gateway.** `HumanApproval` and `rule_dsl_policy` no longer
  ask when called outside the gateway, or inside a combinator that builds its
  own deny: the call is refused even with a reviewer attached. This needs a
  changelog and an API reference entry.
- **A hook's output now waits for the person.** A short-lived token or a
  timestamp that a hook puts into the input can expire before the call runs.
- **The guarantee of 015 FR-012 changes form.** Today a hook cannot revive a
  call the policy denied, because it never sees one. After this change it may
  rewrite such a call into one the policy allows; what runs is always an input
  the policy judged. A hook's rewrite can no longer pass a rule that denies it.
- **Hooks see more calls.** `before_tool_use` also fires for calls that the
  policy or the person then refuses. A hook that treats it as "this call will
  run" must move to `after_tool_use`. This is a behavior change for every host
  that registers such a hook and needs a changelog entry. With no hook
  registered this point changes nothing.
- **Fewer questions.** Where two policies both ask today, the person gets one
  request. A later policy's deny comes with no request at all.
- **Budgets can count refused calls.** A budget or quota policy composed after
  an asking policy is now evaluated before the answer, so a call the person or
  the precheck refuses may be counted. The host's own assembly composes none.
- **A hook's input becomes visible.** A value that a hook puts into the input,
  for example a token, now appears in the approval request and in any event
  replay store. Today it appears in neither. `docs/hooks.md` must say so.
- **The hook stage works on a copy.** The gateway copies the input it gives the
  hooks and the one it gets back, nested values included. If no hook returns a
  modification, an edit of the payload in place no longer changes the call.
  Hooks of one call still share nested values with each other, so such an edit
  can be part of what another hook returns; the policy, the person and the tool
  then all get that same input.
- **Unchanged.** A custom policy that asks through the broker itself keeps
  working, with its question before the precheck. A call that needs no question
  runs no precheck. Checkpoints, defaults and dependencies do not change.

## Known limits

- When a hook changes a call that needs no approval, the tool row still shows
  the original input. So does any call after its conversation is reopened,
  because replay rebuilds it from the model's request.
- The CLI shows only the tool's name in an approval prompt (#67). It gains the
  earlier refusals, but it does not show the input or that a hook changed it.
- A session-scoped yes still covers later calls of that tool, whatever a hook
  does to their input.
- The trace a hook's prompt annotation leaves (#45, last paragraph) is not
  covered.
- With a reviewer attached, a stale-write refusal tells the model that a file
  exists before anyone approves; before, a person had to say yes first. This
  follows from D5. It matters where a rule denies `read_file` on a path but only
  asks for `write_file` there.
- `glob_files` still asks about a `pattern` that leaves the folder, and refuses
  it afterwards; its precheck covers `path` only (D5).
- A custom policy that asks through the broker itself does not know that a
  hook changed the input, so its dialog still shows the model's input unless the
  policy passes `effective_input` itself.

## What acceptance covers

The maintainer's authorization of 2026-12-22 covers the four points that need a
separate yes under `AGENTS.md`: the new stage order (D1), the public verdict
`PolicyAsk` (D2, D3), the optional precheck protocol beside the adapter SPI
(D4), and the optional event field with its web contract change (D7).

## Evidence the implementation must show

- Each #44 scenario (outside the folder, stale write, plan mode) ends with its
  reason and no `approval-requested` event, also under the desktop's
  workspace-tools composition.
- With no reviewer attached, an "ask" call is refused with the no-reviewer
  reason and no precheck runs.
- A precheck refusal keeps its category and fires `after_tool_failure`.
- A hook that rewrites an allowed path to a denied one is refused.
- The approved input equals the input the adapter receives, in the web and
  desktop dialog and on disk.
- A file changed while the approval is pending is still refused.
- A combinator that knows only allow and deny refuses a `PolicyAsk`.
- With no hook and no asking policy, the event stream is the same as before.
- The finished change passes code review and architecture review.
