# ADR 0031: One conversation may change files without asking each time

- **Status**: **Accepted** (2026-12-30) by the maintainer, with the file rule of D4 and with D3:
  the grant does not survive closing the conversation.
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: none. It replaces one rule of **ADR 0023** (D5: write
  and edit ask every time, and no approval is remembered), and with it FR-007 of unit 095.
  Verified units are not edited (issue #35), so this ADR is the record. The "Amended by" line
  of ADR 0023 points here.
- **Related**: issue #60; ADR **0023** (D1, D3, D4, D6), ADR **0024** (D2, D4, D7);
  Constitution **V** (Gateway chokepoint) and **X** (default-preserving).

## Context

In the desktop app the assistant can write and edit files in the folder that is bound to the
conversation. Each write and each edit waits for the person. Work that touches twenty files
asks twenty times, and a person who is asked that often stops reading what they allow.

Three facts about today's code shape the answer:

1. **Showing the button is not enough.** The sidecar and the host already accept an answer
   with the scope `session`. The workspace rules never look for one: their ask is not
   remembered, and only the general approval policy reads the approval memory.
2. **That memory is the wrong place.** Its key is the tool's name alone, so it cannot leave
   out single files, and it stores denials as well.
3. **The sidecar handles only listed requests beside a run.** All others wait until the run
   ends. Taking a grant back has to be one of the listed ones.

## Decision

- **D1 — One grant, for file changes in this conversation's folder.** It covers `write_file`
  and `edit_file` together. It covers nothing else: no other tool, folder or conversation.
- **D2 — Only an answer can give it.** The person gives it by allowing a pending write or edit
  with the scope `session`. No setting, start-up option or separate request turns it on. A
  denial covers its own request only, whatever scope it carries.
- **D3 — It lives in memory, with the open conversation.** It is a field of its own, apart
  from the approval memory, and it is not in a checkpoint. It ends when the conversation is
  closed, and a reopened one asks again. One-shot runs, forks and child runs never have it.
  - *Clarified while building (2026-12-30).* The desktop window reopens the conversation for
    each new message, so that changed skills, memory and folders count at once. That is not
    closing it. The window names the subscription that the message follows on from, and the
    runtime then hands the grant over, only for the same conversation, the same pane, no run
    under way and the same folder on disk. Every other reopening starts without a grant, also
    after the folder was linked to another place.
  - Reloading the window takes the grant back, because the window no longer shows it.
- **D4 — Files that may run by themselves still ask.** A path asks every time when one of its
  parts, below the bound folder, starts with a dot (`.git`, `.github`, `.vscode`, `.husky`,
  `.env`), or when the file is `package.json`, `Jenkinsfile` or `azure-pipelines.yml`.
  - The check uses the resolved path and ignores upper and lower case. The host layer builds
    it from the tool adapter's own scope check, so there is still one definition of "inside
    the folder" (ADR 0023 D4). The generic rule language does not change.
  - A path that cannot be resolved asks. So does one with a part that Windows would store
    under another name: a part that ends in a dot or a space, or that holds a colon. A new
    file named `package.json.` is written as `package.json` there. Both the path as given and
    the resolved one are tested, without the drive part, on all systems.
  - Allowing such a file covers that one request. A `session` scope on it gives no grant.
- **D5 — The Gateway decides, not the window.** The workspace rules read the grant at the
  decide stage. With it, their ask becomes an allow; it changes no other verdict. A deny still
  wins, and an ask from another rule still asks. The folder check, the check for a file that
  changed since it was read, and the need for a bound folder stay as they are.
  - An ask says whether a `session` answer may give the grant. When several rules ask about
    one call, it may only if every one of them says so.
  - The grant is written before `approval-resolved` is sent.
  - The rules see the input that will run, also when a hook changed it. With the grant on, a
    changed input is not shown to anyone first, unlike ADR 0024 D7.
- **D6 — It can be taken back at any time, also during a run.** One new desktop request does
  it, only from the pane that owns the conversation, through a new method of the host's
  session. It names no pending request, so it does not take the route of the answers. It is
  handled as soon as it is read, also when a message was sent just before and its run has not
  started. This is a new kind of request beside a run: it takes no lease, touches memory only,
  and checks the owner and clears the grant without waiting in between. It takes effect at the
  next decision; a change that was already decided may still finish. The window says "asking
  again" only after the runtime has confirmed it.
- **D7 — The person can see it.**
  - The approval request says whether a `session` answer is possible. This is one optional
    field on the event; without it, no choice is offered.
  - Whether the grant is on comes from the runtime: in the reply to the take-back, in the
    reply that opens a follow-up, and in one optional field on `approval-resolved`. That field
    has a value only where D8's option is on; elsewhere it is null.
    The `scope` of that event stays what was answered, as today. The window does not work the
    state out itself.
  - While the grant is on, a line under the message box says so and holds the button that
    takes it back. The status line no longer says that every action asks first.
  - Each change that was made without asking is marked in the activity column. The window
    sets the mark for a write or an edit that ran with no approval request.
- **D8 — Nothing changes for others.** The workspace-tools setting of the host gains one
  option that makes the grant possible. It is off by default, and only the desktop turns it
  on. Another host that uses the setting keeps asking every time, whatever scope an answer
  carries. The web app and the CLI do not use the setting.

## What this does not protect against

- **Instructions hidden in a file.** The assistant may read text that tells it to change other
  files. With the grant on, no person sees such a change before it is made.
- **Code that the person runs later.** D4 covers files that tools commonly run by themselves.
  A changed test, script or source file does its harm when somebody runs it. No list is
  complete.
- **Mistakes.** The desktop set has no tool that undoes a change. A folder without version
  control has no way back.

## Alternatives rejected

- **Only show the button.** The answer would be accepted and the next write would ask again.
- **Use the approval memory.** It knows only the tool's name (Context, 2), so D4 could not hold.
- **Remember it per folder, also after a restart.** Nobody would remember having given it.
- **A switch that is always visible.** The drawn layout B had one. One stray click would allow
  the whole conversation, past the two steps in the approval block.
- **Cover every file.** A change to a Git hook or a CI workflow can run code that nobody
  started.
- **A list of allowed paths.** Safer, but the person has to know the paths before the work
  begins.

## Consequences

- A long edit asks once. The person gives up the look at each change before it is made.
- These parts grow, each by an addition: the workspace-tools setting, the ask verdict and how
  asks combine, the approval broker, the run context, the controller's and the host's
  session, a path check that the tool adapter offers to the host layer, the two approval
  events with their generated web types, and the desktop protocol. Checkpoints do not change.
- Every follow-up message in the desktop app now replaces the open subscription in one
  request, also without a grant. Before, the window released it first and then opened a new
  one. The host's `resume_session` gains the parameter `continues` for this.
- The desktop's main process takes the grant back when the window is reloaded.
- For every other tool, "Allow for session" in the desktop app still answers one request, as
  before. The window sends that scope only where the request offers this grant.
- Projects that keep much of their work in dot folders are still asked there every time.
- The work needs a code review and an architecture review before it is merged, because it
  changes how a permission is decided.

Two other points of issue #60 are not part of this: a waiting approval has no time limit, and
after a stop the model is told "reviewer disconnected".
