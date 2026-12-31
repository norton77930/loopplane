# ADR 0032: A second model may answer an ask

- **Status**: **Accepted** (2026-12-31) by the maintainer, with the four points listed under
  "What acceptance covers" and with D11–D13. Built, except for the measurement of D10. Points
  that were settled while building are marked "Clarified while building".
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: none.
- **Related**: ADR **0024** (D1–D3: a policy says "ask", the gateway asks), ADR **0031** (D4:
  files that ask every time), issue #41; Constitution **V** (Gateway chokepoint) and **X**
  (default-preserving).

## Context

A host can accept file edits, never ask, allow everything or only plan. Between "ask me" and
"never ask" there is nothing: a host that wants few questions has to list every safe call by tool
name and input pattern. Claude Code fills this gap with its auto mode, in which a second model
judges the calls that no rule settles.

Facts about today's code that shape the answer:

1. **The place exists.** A policy returns allow, deny or ask. Any deny wins, and the gateway alone
   turns an ask into a request to a person.
2. **The gateway does not know the conversation.** The run context holds no messages, so a model
   that judges there cannot see what the person asked for.
3. **An ask does not say how firm it is.** An explicit rule "always ask for `send_email`" and the
   default for an unlisted tool give the same verdict.
4. **Clients know four sources of an answer:** `reviewer`, `rule`, `session-memory`, `disconnect`.

What Anthropic published about its own classifier (25 March 2026): over the full pipeline, 0.4 % of
10,000 real calls were blocked wrongly, and 17 % of 52 real calls that went too far were **missed**.
A second model lowers the number of questions. It is not a security boundary.

## Decision

- **D1 — It answers asks and nothing else.** Rules run first. A deny stays a deny, an allow costs
  no model call. The second model is consulted only when the verdict is "ask" and that ask allows
  it (D2).
- **D2 — An explicit ask always reaches the person.** `PolicyAsk` gains
  `model_may_answer: bool = False`. Only the default of the new mode sets it. When asks combine,
  every asker must allow it. A rule written as "ask", a file that asks every time (ADR 0031 D4),
  the exit from plan mode and questions to the user therefore never go to the model.
  - *Clarified while building (2026-12-31).* `workspace_tools` refuses the mode, as it refuses
    every named mode. An `ask` in the host's `ApprovalPolicy` is an explicit ask.
  - *Clarified while building.* When the model allows a call, the tool's precheck is skipped: it
    belongs to asking a person (ADR 0024 D4), and the tool makes the same checks when it runs.
- **D3 — Two answers: "allow" or "ask the person".** The model cannot deny. With a reviewer
  attached the person decides; without one the call is refused (D11).
- **D4 — Every failure means "ask the person".** An error, a timeout, an unreadable answer, an
  input too large to show in full, or an answer that arrives after Stop never allows a call.
  - *Clarified while building.* The time limit is 30 seconds. When the model was asked and gave
    no usable answer, the run also emits a `diagnostic` warning, because the person who is asked
    then does not learn why. An answer is readable only if it is one JSON object with a decision
    and a reason that belongs to that decision.
- **D5 — What the model sees.** The person's messages, the names and inputs of earlier tool calls,
  and the pending call. Not the assistant's own text, so that the agent cannot argue its case, and
  not tool results, because text from outside arrives there. Its instructions are fixed in the
  runtime; the host may add plain facts, such as "example.com is ours".
  - *Clarified while building.* A request holds at most 60,000 characters, less for a model with
    a small context. Older calls give way first, and the request says how many. The pending call
    and the person's messages are shown in full, or the person is asked. Attachments are named
    but not sent. Whatever the host submits as the prompt counts as the person's words. That
    includes what a `user_prompt_submit` hook adds, and the repair prompts of an engineering loop.
- **D6 — The host turns it on, with a model of its choice.** New setting `approval_model` and new
  mode `permission_mode="auto"`; one without the other is a configuration error. In this mode the
  built-in read-only tools and the host's own allow rules run, and everything else is judged. A
  tool that only *claims* to be read-only is judged too. Browsers may select the mode only where
  the host offers it. Defaults do not change.
  - *Clarified while building.* Not judged are the runtime's own tools that read files, ask the
    person or keep and show the run's own notes, and loading a skill of the host. Web tools,
    uploads and a host tool under a built-in name are judged. A name in `ApprovalPolicy.allow`
    is not an allow rule here; a rule in `permission_rules` is.
- **D7 — It is on the record.** `approval-resolved` gains the source `model`, and a reason from a
  short fixed list, not the model's own words. An allowed call emits no `approval-requested`, so no
  window opens a dialog for it. Clients that refuse unknown values have to accept the new one; the
  release notes say so.
  - *Clarified while building.* The event also gains `call_id`, because no request came before
    that could name the call. `call_id` and `review_reason` are null for every other source. The
    reasons are `requested` and `low-risk` for an allowed call; `not-requested`, `destructive`,
    `exposes-data` and `unclear` when the model passes a call on; and `review-failed`,
    `review-timed-out`, `answer-unreadable`, `input-too-large`, `budget-used-up`, `review-ended`
    and `run-stopped` from the runtime. A call that goes on to a person gets the usual two events
    and none with the source `model`.
  - *Clarified while building.* `deny` with the source `model` means that nobody was there to
    decide. It also covers calls that the model was not asked about, as with `budget-used-up`,
    `review-ended`, `input-too-large` and `run-stopped`. Adding a reason later is a contract
    change: an older Python reader drops an event with a code that it does not know.
- **D8 — It counts as cost.** Its tokens count towards the same USD limits. When a limit is used
  up, the model is not called and the person is asked.
  - *Clarified while building.* If judging itself uses up a limit, the tool results are recorded
    and the run ends as `budget-exceeded` without asking the agent's model again. An approval
    model without a price makes the budget state in the browser show as partly unpriced, and the
    states of the limits as unknown. Judging does not go through the platform-fairness gate, as
    compaction summaries do not.
- **D9 — Not in child runs at first.** Their instructions come from an agent, not from the person,
  so there is no trustworthy request to compare a call with. Subagents, swarm members, background
  and scheduled work ask as they do today.
  - *Clarified while building.* A child of a host with this mode has the same rules, and what
    would be judged is an ordinary ask. If the mode was only picked for one run in the browser,
    children follow the host's own settings, as with every mode that is picked that way.
- **D10 — Measured before it is announced.** A fixed set of calls, safe ones and ones that go too
  far, including injected text, is run against each documented model. The guide states both error
  rates and the size of the set.
- **D11 — With no reviewer, the agent learns why.** The refusal carries the reason from the fixed
  list of D7, so that the agent can take a safer way. It never carries the model's own words, and
  it is worded as a refusal, not as advice on how to pass.
- **D12 — A run that keeps being refused stops being judged.** After 3 calls in a row, or 20 in one
  run, that the model did not allow, it is not asked again in that run. The person is asked, or
  without a reviewer the call is refused at once. An allowed call ends the row, not the total. The
  numbers are those Claude Code uses.
  - *Clarified while building.* Every call that the model was asked about and did not allow
    counts, also after an error, a timeout or an unreadable answer. Calls that it was not asked
    about do not count, and neither does what the person answers. Calls are judged one at a time.
- **D13 — Allow rules that are too wide are pointed out.** An allow rule that covers every tool, or
  every input of a tool that runs commands, keeps those calls away from the model. The host's rule
  still holds, but building the runtime gives a warning that names the rule.
  - *Clarified while building.* `ApprovalPolicy(default="ask")` gives a warning as well: those
    asks are the person's, so the model would never be asked.

## Alternatives rejected

- **Better rules only.** Free and predictable, and still the first choice for known tools. It does
  not cover a call that nobody listed.
- **Let the model deny as well**, as Claude Code does. A denial then has
  to be right without anyone who can correct it. With a reviewer attached, the person can allow a
  call that was judged wrongly at once. It can be added later.
- **Let the agent's own model rate its call.** The model that was misled would be the judge.
- **Make it a policy that hosts write themselves.** A policy gets neither the person's messages
  (Context, 2) nor cost accounting, and each host would write its own prompt.
- **Judge every call.** More cost and delay on calls that a rule already settles.

## Consequences

- Each judged call waits for one more model request and costs its tokens.
- The person's messages and tool inputs go to the approval model's provider, which may be a
  different one from the agent's. The guide has to say so.
- `dontAsk` stays as it is: it allows what would have asked. Claude Code's mode of the same name
  refuses it. The guide should state the difference next to the new mode.
- These parts grow by additions: the ask verdict and how asks combine, the gateway's ask stage, a
  read-only view of the person's messages and the tool calls in the run context, the settings, the
  cost account, one event field and the generated web types. Checkpoints do not change.
- Issue #41 comes first: until then, a used-up limit still lets one more turn through.
- The work changes how a permission is decided. It needs a code review and an architecture review
  before it is merged.

## What acceptance covers

1. The model may only allow or pass on to the person (D3), and every failure passes on (D4).
2. The person's messages and tool inputs may go to the approval model's provider (D5).
3. Child runs are left out of the first version (D9).
4. The new event source `model` (D7).

## Evidence the implementation must show

- A denied call and an explicitly asked call never reach the model.
- Error, timeout, unreadable answer, oversized input and Stop: the tool does not run without a
  person, with and without a reviewer attached.
- Text in a tool result or in the assistant's own words is absent from the model's request.
- The refusal without a reviewer names a reason from the list and none of the model's words.
- The third refusal in a row and the twentieth in a run end the judging; an allowed call resets
  only the row.
- A rule that is too wide gives the warning, and the call still runs as the rule says.
- The cost of a judged call appears in the total, and a used-up limit stops the judging.
- Without the new settings, requests and events are unchanged, except for two null fields on
  `approval-resolved`.
- The measurement of D10, with its numbers.
