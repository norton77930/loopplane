# ADR 0029: Old web conversations can be read, reopened and forked

- **Status**: **Accepted** (2026-12-24) — the maintainer accepted it together with the
  answer on the cost limit (D16). It is built in the steps of "Order of work".
- **Deciders**: LoopPlane maintainer.
- **Supersedes / superseded by**: supersedes none. It narrows "responses MUST be
  metadata-only" in 011 NFR-006 (by D1), "gap-free" for event numbers in 001
  `runtime-events.md` and ADR 0006 D1 (by D5), "first record" for `session-meta` in
  001 `data-model.md` (by D13), and `session.history` and `session.fork` in 078
  `desktop-rpc-v1.md` (by D15). It adds a method to the `CheckpointStore` Protocol of
  ADR 0008 (by D14). Verified units are not edited (issue #35), so this ADR is the
  record.
- **Related**: 074 **FR-011** and user story 2, scenario 3 (a fork contains the
  selected context). 078 `desktop-profile-workspace-and-audit.md` §8 (a fork's audit
  is its own; kept by D13). 079 **FR-028** (Stop ends the live connection; unchanged). 011
  **NFR-001** (the web layer uses only `loopplane.host`). ADR **0005** D6 (the
  per-session cost limit restarts on resume; unchanged). ADR **0006** and **0012**
  (event replay). ADR **0009** (host pool). Constitution **IV** and **VI** (see D1).
  Issues **#48**, **#105**, **#152**.

## Context

On the web, a conversation that is not open right now is as good as lost:

1. **It cannot be read (#105).** `GET /sessions/{id}/history` gives roles and block
   counts, not text. After a server restart it answers 404.
2. **It cannot go on (#48).** After Stop, a page reload or a server restart, every
   message is answered with 404. The records are complete and the CLI and the
   desktop app do resume them. The web host has no route for it: `POST
   /sessions/{id}/resume` only loads the history into memory.
3. **A fork is empty (#152).** `fork_session` creates a conversation without copying
   anything. This is so on the desktop too. The number that the clients send as the
   fork point is the message's place on the screen. It is neither a record number nor
   an event number, and any number is accepted.

Calling the runtime's own `resume_session` from a new route solves 2 in the simple
case. A prototype on the real web host also showed what goes wrong around it:

| Situation | What happens without a further rule |
|---|---|
| Stop, then reopen at once, while the old answer is still ending | File store: both runs write, record numbers repeat (10 of 10 tries). SQLite: one of the two messages fails with 500 (10 of 10) |
| A client that stayed connected, or comes back with its last event number | It gets nothing of the new answer, because events count from 1 again. A durable replay store overwrites old frames, and when it is full it drops every new one |
| The agent uses a tool after the reopening | It works in the folder in which the server was started, not in the host's folder |
| The server was killed inside a tool call; the conversation is then reopened twice | The second time, the model gets the tool result after a later message instead of right after the call |
| Two model hosts with a store each, and the person's default model has changed | The request to reopen is never answered |
| The fork is made by appending record by record | 2,000 records take minutes, because every append waits for the disk (25 s for 367 records with the file store, for 77 with SQLite); one write takes under a second |

## Decision

### Reading

- **D1 — A new route returns what was said.** `GET /v1/sessions/{id}/messages`,
  for the owner only (everybody else gets 404). It reads the stored records through a
  new method of `LoopPlaneHost`, so it needs no open conversation, takes no run slot
  and is not subject to admission. Each item has the number of its record
  (`position`), its time and either a role with blocks (text, tool call, tool result
  with its artifact reference) or how a run ended. An image is named but its bytes are
  left out, and so are a provider's signatures. The method returns a view that belongs
  to the host, not stored records, as the turn audit does. Constitution VI wants
  history to come from events. Here the source is the records, because no store keeps
  every event of a conversation; the turn audit already reads them. `/history` stays as
  it is. The answer is the whole conversation, without pages: 500 messages are 0.4 MB
  and take 0.1 to 0.2 seconds, and large tool results are already stored apart.

### Reopening

- **D2 — Selecting reads, sending reopens.** Selecting an old conversation only
  reads it. When the person sends a message, the page first calls `POST
  /v1/sessions/{id}/open` and then sends as usual. The same conversation goes on;
  no new one appears in the list. Stop keeps its meaning. An open conversation holds
  its host's only run slot until it is stopped, so opening on selection would let
  people block each other by looking around.
- **D3 — Reopening is treated like opening.** It passes the same slot, admission and
  drain checks and gives the same 409 and 429 answers, so the page can offer "End it
  and send" as today. A conversation that is already open answers 200 with its id;
  one that is still closing, after Stop or for another reason, does not count as open
  (D4). Two requests at the same time open it once. Unknown conversations, those of
  somebody else and those without an owner get 404. The route uses
  `host.resume_session` with the person's id, never `host.resume`, which attaches
  nobody who could answer an approval.
- **D4 — It waits for the earlier opening.** When an opening ends, by Stop or otherwise,
  two things can still be under way in this process: the run, and the closing of the
  opening itself. The route waits up to five seconds for both and then answers 409 with
  its own detail, for which the page does not offer "End it and send". It asks every
  host that uses the conversation's store, and with a host pool every host of that
  person. When an opening ends, it removes only its own entry from the list of open
  conversations. `LoopPlaneHost` gets a small public method for this wait, because the
  web layer cannot see today whether a run is still ending. The runtime itself does not
  refuse: three existing tests need a resume during a run.
  *Update 2026-12-28 (#161): Stop now ends the wait for the model at once. Before, a
  stopped run went on until the model sent its next part, so with a quiet model the route
  answered 409. The wait of five seconds stays, for a run that takes longer to end.*
- **D5 — Event numbers go on rising.** The runtime starts the events of a resumed
  conversation at *next record number × 1,000,000*. The store only adds records, so the
  numbers rise with or without a replay store and after a restart, as long as an
  opening sends fewer than a million events for each record it stores. The contract
  sentence "gap-free within a process lifetime" becomes "gap-free while the
  conversation stays open; a reopened conversation starts at a higher number". Clients
  keep their last number and need no new rule. Old replay frames are kept.
- **D6 — The folder is the host's.** The route passes the host's working scope. Without
  it the runtime uses the current directory of the server process. The default of
  `host.resume_session` itself does not change.
- **D7 — The model is the stored one.** The host is chosen as for a new conversation,
  with the model named in the records; with a host pool it is the person's own host. If
  the records name no model, or one that is no longer offered, the person's default
  applies. Without a host pool, if the store of the chosen host does not hold the
  conversation, the host whose store does is used. The answer names the model, so the
  page can show a change.
- **D8 — A failure stays with its conversation.** Whatever goes wrong while one
  conversation is opened or used gets an answer and does not touch another conversation:
  404 if the conversation is gone, 409 or 429 only if something is busy, otherwise a
  general 500. The function that words this answer today gives 409 for every cause it
  does not know, and the page would then offer "End it and send" for a conversation that
  no longer exists. This decision also covers new conversations, and it is done first,
  on its own.
- **D9 — An interrupted tool call is repaired in its place.** `rebuild_session` adds
  the missing result before the next message of the person, not at the end of the
  history. The records do not change. This applies to the CLI and the desktop too.
- **D10 — `/resume` leaves an open conversation alone.** Today it replaces the state
  in memory. An open conversation then loses its folder, its cost figure and its
  reviewer. In future the route answers 200 and changes nothing if the conversation
  is open. Otherwise it stays as it is.

### Forking

- **D11 — A fork copies the records of whole answers.** The copy goes from the
  beginning to the end of the run that holds the chosen message. A cut inside a run
  would leave tool calls without a result. A run ends with its termination record or,
  if the server was killed in it, before the person's next message; so only the last
  run can be one that has not ended. Position 0 means everything finished, which
  is what the desktop's sidebar sends. The number of a conversation's own entry
  (`session-meta`) means everything finished before it, so a fork at record 1 is empty,
  as an existing test expects. Any other number that names no record, or a record of a
  run that has not ended, is refused with 400. So is a fork on a host that stores no
  records.
- **D12 — The fork stands alone.** It gets the copied records, numbered from 1, a copy
  of their stored result files (the same references, with the fork's id in their
  metadata), and its own entry (owner, title, model, where it came from). The entries of
  the source, `session-meta`, are not copied. The fork is made on the host that holds
  the source. Deleting the source does not touch it. A fork uses as much space as what
  it copies.
- **D13 — The fork's own entry comes after the copy.** This marks, without a new field,
  what was copied: the records before a conversation's first `session-meta`. The turn
  audit leaves them out, because the fork did not run those turns. A fork made before
  this change has its entry first and so keeps all its turns. The number that a fork
  stores about its origin cannot serve as the mark, because old forks hold arbitrary
  numbers there. Nothing in the code needs the entry to be first.
- **D14 — One write.** The `CheckpointStore` Protocol gains a method that writes many
  records in one step, so a crash leaves a whole fork or none. The file, SQLite and
  Postgres stores implement it; on the desktop this write waits for the disk (ADR 0027
  D3). An embedder's own store without the method goes on working, but a fork is refused
  with 400. The records are written before the result files. If the process ends between
  the two, the fork is listed and the person can delete it. On the desktop a backup
  fails until then.
- **D15 — The clients send the record number.** On Fork the client sends the `position`
  that D1 gave for the message. The desktop's history call reads through the same host
  method and passes the number on, and its fork call says that a position was refused
  instead of "not found". This replaces the place on the screen.

### What does not carry over

- **D16 — Limits and answers of the earlier opening.** The cost limit per conversation
  starts from zero, as ADR 0005 D6 says, and the monthly limit per person goes on
  counting. The page labels the figure "since this conversation was opened". "Allow"
  and "Refuse for this conversation" are forgotten and the person is asked again. The
  `session_start` hook fires again with the first message.

## Options considered

- **Text in `/history`.** Rejected: 011 promises metadata there, a test pins it, and
  other clients read it.
- **Replay the history as events** (`controller.attach`). The page could feed it to the
  code that draws live events. Rejected: the page does not draw the person's own words
  from events, and the answers of several runs run together. They would also use event
  numbers and reach clients that are still connected a second time.
- **Keep the conversation open after Stop.** Rejected: 079 FR-028 promises that Stop
  ends the live connection, and the slot would stay taken.
- **A new conversation that contains the old text.** Rejected: every Stop would add an
  entry to the list and break links between the two.
- **Continue from the highest number in the replay store.** Rejected: it is wrong
  without a durable store and when the store missed frames. Taking the clock instead
  fails when a second worker's clock is behind. Deleting the old frames is wrong for
  everybody who kept a number.
- **Refuse to resume while a run is ending, in the runtime.** Rejected, see D4.
- **Fork at the exact message.** Rejected, see D11. The person sees at most the rest of
  the same answer.
- **A fork that points to its source instead of copying.** Smaller, but deleting the
  source would break it, or could not be allowed.
- **Carry the cost over.** About 36 lines in six files, and a new field in the
  termination record. Rejected: a new conversation starts from zero as well, so it
  protects little. The monthly limit is the one that holds per person.

## Consequences

- The web host now answers with conversation text outside the event stream. It is the
  owner's own text, and the search route already returns parts of it.
- **An embedder that uses the cost limit per conversation as a hard stop loses it on
  the web:** Stop and a new message start it again. The guide for cost limits will say so.
- A message that was stopped before any answer is shown, but the model does not get
  it (001's rule for cancelled runs).
- If the stored model is no longer offered, the conversation goes on with another one.
- The clients, the generated API types and the route snapshot change with D1, D2 and
  D7. These changes to the API are additions, with two exceptions. Some fork requests
  that answer 200 today are refused with 400: a number that names nothing, a host that
  stores no records (D11), a store without the method of D14. And `/resume` does nothing
  for an open conversation (D10).
- An embedder's own `CheckpointStore` no longer satisfies the Protocol for a type
  checker until it has the method of D14.
- Event numbers become large. JavaScript handles them exactly up to nine billion
  records in a conversation.
- **Several web workers over one store** need `admission=` with a shared store, as
  for runs today. While a person may hold one opening at a time, which is the default, it
  keeps a conversation open in one worker only (tried with two); with a higher limit it
  does not. Without it two workers can open the same conversation. The file store then
  mixes both; SQLite answers one of them with 500.
- Existing forks stay empty.
- Not covered: a power failure that takes every record written since the conversation was
  last opened also takes its number range back. A client that reconnects then misses
  events until the new numbers pass the old ones.
- Not covered: a client that is further behind than `event_replay_limit` still loses
  the middle when it reconnects, and with a host pool only the default host's store is
  searched for old conversations.
- Not covered: a stop in one web worker followed at once by an opening in another. The
  wait of D4 sees only runs of its own worker, and `admission=` does not count a run that
  is still ending (ADR 0025), so both workers can write. The same holds for a rename, a
  star or a context that another worker writes while the conversation is open.

## Verification

Tried with a prototype of D1 to D6, D8, D9 and D11 to D14, loaded from outside, with the
file and the SQLite store (Windows). D7 was tried in part, D10, D15 and the page
itself not at all. Postgres was only read. No real model provider was used.

- Read, reopen and send after Stop, after a server restart and in a fork; the model
  gets the earlier messages, and tools work in the host's folder.
- Stop during a tool call and reopen at once: no record number repeats.
- Stop and reopen at once with `admission=` whose store answers late: works with D3 and
  D4. When a closing conversation counted as open, the next message got 404; when it was
  ignored, afterwards nobody could open a conversation.
- Two people with a host pool over one store reopen at the same time: both go on (D7).
  When the host was the one that lists the conversations, the second got 409.
- Four requests to reopen at once: one conversation, no 500.
- The record disappears while it is being reopened: the answer is 404, and somebody
  else can still open a conversation.
- A connected client sees only rising event numbers.
- Killed inside a tool call, then reopened three times: every tool call is followed
  by its result.
- After the source is deleted, the fork can still be read and its large result opened.
  The desktop starts and makes a backup after a fork. A new fork has no turns in its
  audit, a fork of a fork neither, and a fork made earlier keeps its own.
- With one rule taken away, the same check fails or hangs: D5, D8, D9 and D11.
- The related tests of the repository (78 files) with D5, D8, D9 and D11 to D14 loaded.
  This run found three things that are now in the decisions: the audit (D13), record 1
  (D11) and the resume during a run (D4).

The implementation still has to show:

- Each row of the table in Context as a test that fails without its rule.
- Rising numbers with the ring, the file and the SQLite replay store with a small
  window, on the live channel and with the terminal client.
- A second person can open a conversation after every kind of failed opening.
- The model hosts with one store and with a store each, a pool with two models for one
  person, and a model that is gone (D4, D7).
- The page: read, send, "End it and send", fork from a message, in a real browser.
- Postgres for D14, and a real provider for D9.

## Decided by the maintainer

- A person may start the cost limit per conversation again by pressing Stop and writing a
  new message (D16, 2026-12-24): a new conversation does the same today, and the monthly
  limit goes on. A hard stop would need the cost stored with the conversation (see "Carry
  the cost over").

## Order of work

1. D8 and D10, on their own.
2. D5 and D9 in the runtime.
3. D1 and the page that shows it (#105).
4. D2 to D4, D6, D7 and D16 (#48).
5. D11 to D15 (#152).

## Rollback

Each step can be taken back alone, from the last to the first. Nothing is converted.
Forks made in between stay valid conversations, but without D13 the audit counts their
copied turns as their own. Whoever takes back D5 also clears the event replay store,
because events that count from 1 again would lose against the large numbers in it.
