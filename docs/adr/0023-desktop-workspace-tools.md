# ADR 0023: Desktop workspace tools and in-run answers

- **Status**: **Accepted** (2026-12-04) — the maintainer set the four
  decisions and approved this ADR before planning.
- **Amended by**: ADR **0031**, for D5 here: the person may let one conversation write and edit
  without asking each time, except for files that may run by themselves.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: Supersedes nothing. Leaves 083 FR-016 in
  force. Clarifies, without editing it, how the 078 desktop RPC contract's
  "mutates" mark on answer methods relates to the profile mutation lease.
- **Related**: Constitution **V** (gateway chokepoint), **VII** (public-safe
  failures), **X** (default-off). Units **078**, **083**, **039**, **066**,
  **095**.

## Context

The desktop sidecar builds its runtime with a model, storage and capability
management only. The tool list is empty, so the gateway answers every call with
"unknown tool". The CLI's default is the same; tools were never connected.

083 FR-016 forbids the sidecar from importing a tool or gateway module and from
executing a tool.

A session with no bound folder still has a working scope. In the desktop
sidecar it is the profile root; in the host it falls back to the process's
current directory. File tools confine paths to the working scope, so an unbound
session would otherwise act on the profile's own files or on a directory nobody
chose.

The built-in tool adapter offers its tools as one set, including command
execution.

The sidecar handles frames in order and answers only `interaction.cancel` while
an `interaction.submit` runs. Answer methods also take the profile mutation
lease, which the running submit holds. An approval or question raised during a
run could therefore never be answered. Nothing can raise one today.

## Decision

- **D1 — Assembly behind the host layer.** `loopplane.host` gains one opt-in
  entry point that turns a small declarative workspace-tools setting into the
  tool adapter and the permission rules. The sidecar passes that setting and
  imports nothing from `loopplane.tools` or `loopplane.gateway`. 083 FR-016 is
  unchanged, and the boundary test that guards it keeps passing unchanged.
- **D2 — A fixed first set.** Read, list or match names, search content, write,
  edit, and ask the user. Command execution, network tools and external-server
  tools are not offered. The set is fixed in the host entry point, not chosen by
  the renderer or by a request.
- **D3 — Tools need an explicitly bound folder.** A run is offered the set
  only when the desktop profile bound a workspace folder to its session. The
  fallback scope never grants tools: the host refuses a bound session that
  names no folder. The run carries one boolean, set by the host caller when it
  opens or resumes the session and not checkpointed. The set is registered in
  the gateway with a mark. For a run without the boolean the gateway leaves
  marked tools out of what the model is offered, and the gateway itself denies
  a marked call that arrives anyway, at the start of the decide stage, before
  any policy or approval. The mark cannot be registered without that denial.
  One-shot runs, forked sessions and child hosts are always unbound. The
  maintainer chose this on 2026-12-04 over offering the descriptors and
  denying every call, and over a second tool-less host.
- **D4 — Confinement reuses the existing check.** Paths are resolved against
  the bound folder by the built-in tools' existing scope check. No second
  definition of "inside the folder" is added.
- **D5 — Write and edit ask every time.** The permission rules from D1 answer
  `ask` for write and edit and `allow` for read, list, search and ask the
  user, using the
  existing rule language and the existing approval request. No approval is
  remembered, whatever scope an answer carries; the desktop request protocol
  keeps its scope field unchanged. The decision is enforced at the gateway, not in the window.
  The rules decide these seven tools only. Any other tool a host has, such as
  the managed MCP and skill tools the desktop already offers, is decided as
  before (maintainer ruling 2026-12-04, after review showed that a
  deny-everything-else default would have switched those tools off).
- **D6 — An answer belongs to its run.** An approval decision or a question
  answer for the pending request of the run in progress is handled while the
  submit is in flight, as cancel already is. It does not acquire the profile
  mutation lease as a new mutation: it is admitted under the lease the run
  already holds, and only when it names that run's pending request and comes
  from the pane that owns the run. Every other answer is refused. A repeated
  answer has no further effect.
- **D7 — Backup and restore stay exclusive.** A run cannot start while backup
  or restore holds the lease, so no request can be pending then. D6 opens no
  path to a file change during that time.
- **D8 — A small additive runtime seam, no format change.** D3 adds exactly
  this: an optional `workspace_bound_only` argument on gateway adapter
  registration; one new gateway method, `descriptors_for`, that lists what a
  run is offered by calling the existing listing and leaving marked tools out
  for an unbound run; the denial of D3 inside the gateway's decide stage, whose fixed sentence
  is an exported constant; an
  optional `workspace_bound` argument on the host's and the controller's
  session open and resume; and one in-memory boolean on the run context. The
  loop calls the new method at its one listing call. The existing listing
  method is unchanged, so a gateway subclass that overrides it keeps working.
  The maintainer approved the seam on 2026-12-04 and this shape, after code
  and architecture review of a first version, on the same day. Event and
  checkpoint formats and the gateway stage order are untouched. Desktop RPC
  changes are additive. Hosts that do not opt in behave as before.

## Alternatives rejected

- **Let the sidecar import the tool adapter.** Smallest diff, but it removes
  the 083 boundary that keeps tool execution out of the process that speaks to
  the renderer.
- **Always register tools and rely on the working scope.** An unbound session
  would act on the process's current directory.
- **Give answers their own mutation.** The answer would wait for the lease its
  own run holds. Releasing the lease while a run waits would let a backup or
  restore start in the middle of a run.
- **Answer every request concurrently.** It would drop the ordering that other
  desktop methods rely on. Only the two answer methods join cancel.

- **Offer the tools to every run and deny at the decide stage only.** No
  loop change, as plan mode does, but the model spends a turn on a call that
  can only be refused.
- **A second host without tools for unbound sessions.** No runtime change,
  but backup, restore and shutdown would each manage two hosts.

## Consequences

- A conversation with a bound folder can read, search and, with approval,
  change files in it. A conversation without one explains why it cannot.
- The host layer gains one public opt-in entry point; it is part of the host's
  surface from then on.
- A subset of the built-in adapter's tools must be selectable without offering
  command execution. How is a plan decision; it must not change what other
  hosts get by default.
- The 078 contract text still marks answer methods as mutating. That stays
  true: an answer can lead to a file change. What changes is which lease
  admission it uses. A wording amendment to 078 is the maintainer's call.
- Open for the plan: the exact shape of the workspace-tools setting; limits on
  file size and on the part of a change a dialog shows.
