# Changelog

All notable changes to LoopPlane are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and the project aims to follow
Semantic Versioning.

## [Unreleased]

### Fixed

- Tenant fairness with `PostgresTurnPermitStore` (**086**): a waiting turn now has 15 seconds to take
  the place that it was granted, not 5. With 40 waiting turns, living turns needed up to 13
  seconds: the place stayed empty and the turn had to wait again. A turn that needs more than 15
  seconds still has to. The price: a worker that is killed while its turns wait now blocks an
  allowed place for about 15 seconds, not 5; with `max_active_model_calls` of 2 or more, all its
  places are free again within about 30 seconds. The whole effect needs this version on all workers.
- Weighted tenant turns (**087**): a place that is granted to a waiting turn of a killed worker is
  now free again after about 15 seconds; before, it was blocked for a minute, for all tenants. With
  several such waiting turns, all their places are free within a minute of the kill; before, it
  could take two minutes. A turn that was already running when its worker was killed still blocks
  its place for up to a minute. The waiting turns of older workers still have the old times. The
  price: a living turn that needs more than 15 seconds to take its place goes back to the end of
  the line, and the clocks of the workers must agree within a few seconds. With 40 waiting turns
  the slowest needed 6 seconds.

## [0.10.5] - 2027-01-02

This release gives the two stores that share tenant turns through Postgres time limits that fit.
Everything else is as in 0.10.4. There is no new unit.

**Read this before you upgrade:** with `PostgresTurnPermitStore`, you can replace workers with 0.10.2
to 0.10.4 one after the other. Stop workers with 0.10.1 or older first, or move all of them to 0.10.2
before this version. The fixes have their whole effect when all workers have this version. Keep the
clocks of the workers less than 5 seconds apart; otherwise a waiting turn can lose its turn to another.

### Fixed

- Tenant fairness with `PostgresTurnPermitStore` (**086**): a worker that freezes or loses its
  network while it holds the shared lock now stops the others for about 5 seconds. Before, the
  turns of all tenants could wait without end and without an error, and turns that were already
  running could not renew their permits. This needs the new version on all workers. When something
  else keeps the lock for more than 30 seconds, or a call to the database takes more than 35, the
  store now counts as unavailable: a new turn then starts after up to 37 seconds and is shared only
  within its own worker, and a running turn that cannot renew is stopped. Before, a running turn
  whose worker had a dead connection went on after its permit had ended, so more turns than allowed
  could run.
- Weighted tenant turns with `WeightedPostgresTurnPermitStore` (**087**): the store now has the same
  time limits. Its old limit of 5 seconds for connecting and for the shared lock was too short when
  many turns waited (seen with 40): new turns lost their weighted share, and a running turn could be
  stopped although the database was healthy. And there was no limit in the worker itself, so a dead
  connection had the effect described above. The `options` of your own `conninfo` are now kept. A
  permit now has its whole time from the moment the turn takes it, not from when another worker
  granted it. Here too, all workers need the new version, and when the database does not answer, a
  new turn now waits up to 37 seconds, not about 7, before it is shared only within its own worker.

## [0.10.4] - 2027-01-02

This release corrects two more defects in how turns are shared between tenants when the workers use
Postgres. Everything else is as in 0.10.3. There is no new unit.

**Read this before you upgrade:** with `PostgresTurnPermitStore`, you can replace workers with 0.10.2
or 0.10.3 one after the other. Stop workers with 0.10.1 or older first, or move all of them to 0.10.2
before this version. Both fixes have their whole effect when all workers have this version. Keep the
clocks of the workers less than 5 seconds apart; otherwise a waiting turn can lose its turn to another.

### Fixed

- Tenant fairness with `PostgresTurnPermitStore` (**086**): each worker that is killed while its
  turns wait now blocks an allowed place for about 5 seconds. Before, each of those waiting turns
  could block one for a minute, for all tenants. With `max_active_model_calls` of 2 or more, it can
  be several places, all free again within about 10 seconds. A turn that was already running when its
  worker was killed still blocks its place for up to a minute. The whole effect needs this version on all
  workers. Workers with 0.10.2 or 0.10.3 can use the same database; a waiting turn of theirs can
  lose its place in the line when another turn of that worker could not be given back.
- Tenant fairness with `PostgresTurnPermitStore` (**086**): a turn that runs for more than 20
  seconds is no longer stopped with "turn permit renewal lost" just because other turns wait at the
  same time. Before, one renewal in about 20 failed in a stress test with waiting turns. Workers with 0.10.3
  or older still have this until they are upgraded.

## [0.10.3] - 2027-01-02

This release corrects how turns are shared between tenants when the workers use Postgres, and when
`loopplane remote` waits and when it ends. There is no new unit.

**Read this before you upgrade:** with `PostgresTurnPermitStore`, do not run this version on one
database together with 0.10.1 or older. When such an older worker gives a turn to a new one, one of
the allowed turns can stay unused for up to a minute, for all tenants. Stop the older workers first,
or move all of them to 0.10.2 before this version. Workers with 0.10.2 are no problem.

### Fixed

- Tenant fairness with `PostgresTurnPermitStore` (**086**): two turns of one tenant on the same
  worker no longer share a permit. Before, with `max_active_model_calls` of 2 or more, more turns
  than allowed could run, and when the first of the two ended, the other one was stopped with
  "turn permit renewal lost". A permit that could not be given back is now free after at most a
  minute; before, the next turn of that tenant on that worker could take it over.
- CLI (**079**): when the request of your message in `loopplane remote` is cut in the middle of an
  answer, and nothing new arrives, it now says so after 5 seconds and how long it still waits.
  Before, it was silent for up to 103 seconds and then said "could not reach the server". At the
  end it now shows the command to look at the conversation again, because the turn may still be
  running.
- CLI (**079**): after such a cut, `loopplane remote` now stays as long as the answer goes on. Before,
  it ended 103 seconds after the cut, even in the middle of an answer. It now waits until
  nothing new has come for 103 seconds. The time you take to answer an approval or a question does
  not count; before, it could end with "could not reach the server" while you were still answering.
- CLI (**079**): when `loopplane remote` cannot send your answer to an approval or a question, it now
  asks three more times at most, then ends and says why. Before, it asked the same thing without
  end, and with ended input it repeated the request about once a second by itself.
- CLI (**079**): `loopplane remote` now also ends after "reconnect failed; giving up" while the request
  of your message is still open. Before, it stayed open until that request ended.

## [0.10.2] - 2027-01-02

This release closes a security gap: upgrade if your host gives the model the built-in file tools
and other people can influence what it searches for. It contains the fix for GHSA-m8r9-m7h7-9xjm,
which affects 0.10.1 and older. Stop now also ends commands in a container or jail at once. There
is no new unit.

**Read this before you upgrade:** some patterns no longer work in `grep`, `\b` can match differently
beside combining marks, and a client that reads the event stream with its own parser has to skip
comment lines, see "Changed".

### Security

- `grep` (**033**): a pattern from the model can no longer hold up the whole host. Before, one short
  pattern could take hours on a single line of a file, while every other conversation and Stop
  waited. The time now grows only with the size of the pattern and the length of the line.

### Changed

- `grep` (**033**): patterns no longer support look-around, back-references, conditionals, possessive
  repeats and atomic groups, have at most 4096 characters, and large repeat counts such as
  `.{0,10000}` are refused. The message to the model says why. A line that is too long for its
  pattern is left out. The result and the CLI say so; the one-line summary in the apps says so only
  when nothing else was found.
- `grep` (**033**): without `(?a)`, `\b` and `\B` can fall in another place beside combining marks,
  joiners and a few other characters. `\bcafe\b` no longer matches `cafe` with a combining accent
  after it, and `\bm\b` now matches in `m²`.
- Hosts with the web API (**011**, **058**, **071**): an event stream that is silent for 15
  seconds now sends the comment line `: keepalive`, so that a proxy does not close it. It is no
  event and has no `id`. A client that reads the stream with its own parser has to skip lines
  that start with `:`, and a block that then has no `data`, as the SSE standard says.
- Hosts with a `TurnPermitStore` or a fairness gate of their own (**086**): Stop now cancels a wait
  in `take` or `model_turn()`. A turn waits up to 2 seconds for `release`, then cancels it.

### Fixed

- Web app (**018**): logging in or out in one tab no longer clears what another tab shows about
  its conversations, such as how each one ended. Each tab keeps that for itself now, so it is
  gone when the tab is closed, and what an older version stored for all tabs is removed (#86).
- Windows: the stores also work when their folder has a long path (#34). Before, a path of 260
  characters or more failed or read as missing, and a SQLite database already failed at 252. This
  covers events, uploads, memory entries, the usage ledger and SQLite conversations (**001**,
  **021**, **028**, **062**, **071**), and in the desktop app large tool results and their backup
  (**078**). A SQLite database that cannot be used is also closed again. In the desktop app the
  profile folder itself still needs a path of less than about 180 characters, and less for a
  restore; the folder for the backup file still needs a shorter path too. Earlier versions do not
  start with a profile that holds a large result with a path of 260 characters or more.
- With tenant fairness (`platform_fairness`), a Stop or a cancelled request now always gives back
  the turn it held or waited for. Before, the tenant could stay blocked. Stop also ends the wait
  for a turn that another tenant holds, and a model error keeps its cause when workers share their
  turns. After Stop, the connection to Gemini closes at once.
- `run_command` in a container or in the POSIX jail (**052**, **089**): Stop now ends the command
  at once. Before, Stop waited until the command ended or its time limit passed. Stop also
  returns after a few seconds when the container runtime does not answer; the container is then
  removed if the runtime answers again within the time limit of the command.
- `run_command` in the POSIX jail (**052**): the time limit now also ends the processes that the
  command started, no longer only its shell.
- `search_files`, `glob_files` and `grep` (**033**): Stop now also works while one very large
  folder is being listed.
- CLI (**079**): `loopplane remote` no longer reads an endless answer when the server refuses the
  event stream.
- CLI: the exit code stays right when the output cannot be written any more as the program ends
  at a waiting prompt.
- Desktop: the line that no model provider is set up no longer shows up when the app could not yet
  ask whether the running runtime has one.

## [0.10.1] - 2027-01-01

This release closes a security gap: upgrade if your host connects to MCP servers or lets others
supply an `output_schema`. It contains the fix for GHSA-2qxh-pxf3-rmwf, which affects 0.10.0 and
older. There is no new unit: it corrects structured output (**045**) and the tools of MCP servers
(**057**).

**Read this before you upgrade:** some patterns in an `output_schema` are no longer supported, see
"Changed".

### Security

- A JSON Schema from outside can no longer hold up the whole host. A tool's input schema or an
  `output_schema` could be written so that checking against it took hours, while every other
  conversation and Stop waited. A check now ends after about a second of work and fails.

### Changed

- Patterns in an `output_schema` no longer support look-around and back-references, have at most
  4096 characters, and `patternProperties` no longer works together with `unevaluatedProperties`.
  Such a schema is refused before the model is called, and the message says why. In a tool's input
  schema only that one rule is skipped, because the tool checks its own input.
- Patterns in a JSON Schema follow the rules of Rust's `regex`. `$` means the very end of the
  text, no longer also the place before a last line break. A pattern with large counts, such as
  `(...{4}){0,1000}`, is not used on a long text: that check fails.
- The lowest supported version of `jsonschema` is 4.18.3.

## [0.10.0] - 2027-01-01

This release closes a security gap in how JSON Schemas are checked: upgrade if your host connects
to MCP servers or lets others supply an `output_schema`. USD caps now count what they missed
before, Stop ends everything a command started, and a failed tool says why. There is no new
numbered unit.

**Read this before you upgrade:**

- Hosts with MCP servers or an `output_schema`: a schema that refers to another document by its
  address no longer works. Copy that document into `$defs`.
- Clients that read events: `approval-resolved` has two new fields, `call_id` and
  `review_reason`, and `resolution_source` can be `model`. A client that refuses unknown
  fields or values has to accept them. The new source appears only where the host turns on
  the new permission mode, and then no `approval-requested` comes before it. Do not take it as
  the answer to another request that is still open.
- Hosts that use Anthropic: `usage.input_tokens` now includes the tokens read from and written
  to the prompt cache, so the counts and the costs go up and USD caps are reached sooner. Add
  `cache_read_rate` and `cache_write_rate` to your `PricingRate` (ADR 0033).
- Clients that read events: do not add `cached_tokens` to `input_tokens` yourself. It is a part
  of `input_tokens`, for every provider. `usage` has one more field, `cache_write_tokens`. An
  Anthropic event stored before the upgrade still has the old, smaller `input_tokens`.
- Hosts with their own model adapter (`ModelBoundary`): `TokenUsage.input_tokens` must include
  `cached_tokens` and `cache_write_tokens`. If your provider reports them apart, add them, and
  do it before you set the cache rates: otherwise the cost comes out too low and a USD cap
  allows more than it says.
- Hosts with a summary model (`compaction_summarizer`) and a USD cap: set
  `compaction_summarizer_id` to its id in `pricing_table`. Without it every summary gives a
  warning, and after the first one the budget state shows the limits as unknown.
- Hosts that turn on child runs (subagents, background tasks, schedules, swarm members) and set
  a USD cap: what the child runs cost now counts towards the caps of the message and the
  conversation that started them, so the caps are reached sooner and the cost that is shown
  goes up (ADR 0034). A schedule that repeats is paid for by the message that created it: once
  that message has used up `per_message_usd`, no later run of the schedule asks the model.
- Hosts with their own background, schedule or swarm supervisor: `create` and `dispatch` get one
  more optional argument, `budget`. Accept it and hand it to the child host, as you do with
  `fanout`. The functions that build a child host, and your own `run_child` or `run_member`, get
  it too, as the last argument. It is passed also when no cap is set (it is `None` then), so a
  function without it makes every child run fail.
- Clients that read events: `tool-call-completed` has one new field, `denied_by`. It is `hook`
  when a hook refused the call, `policy` when the host's own settings refused it without asking
  anyone, and null otherwise (ADR 0035). A client that refuses unknown fields has to accept it.
- Hosts with their own `UsdLedger`: `add` has to end when it is cancelled. A run now stops waiting
  for a write after five seconds, or one second after Stop, and does not ask again.

### Added

- CLI: `loopplane run`, `chat` and `resume` take `--max-turns N`, the most model turns for each
  message. In Python, `LoopPlaneHost.run`, `session` and `resume_session` take `turn_budget`.
  There is no limit by default. It is not stored with a conversation, and it does not count the
  turns of subagents or other child runs.
- CLI: `loopplane run --output-schema FILE` asks for an answer that matches a JSON Schema.
  Standard output gets only that answer, and only when the command exits 0. The model has to
  support structured output.
- Anthropic: `usage.reasoning_tokens` now says how many of the output tokens the model spent on
  thinking. It is a part of `output_tokens`: do not add the two. Costs do not change.
- Anthropic: `AnthropicConfig(thinking_display="summarized")` asks for a readable summary of the
  model's thinking. It is off by default. Claude Haiku 4.5 refuses it, and on a model that
  leaves thinking off by default it turns thinking on, which is billed.
- Hosts (**066**, **077**): with `permission_mode="auto"` a second model can answer a call that
  no rule covers (ADR 0032). It can allow the call or pass it on to the person, never deny it.
  Set `approval_model` to the model of your choice, and optionally `approval_model_id` for its
  price and `approval_facts`. To let browsers pick the mode for one run, list it in
  `browser_permission_modes`. It is off by default. The person's messages and the inputs of
  tool calls go to the provider of that model. This lowers the number of questions and is not a
  security boundary; its error rates have not been measured yet. The guide "Agent tools &
  permissions" has the details.
- Policy authors (**039**): `PolicyAsk` has a new field `model_may_answer`. It is false by
  default, so your own asks always reach the person.
- Desktop: when the model provider refuses the API key, the ending of the run offers
  `Open provider settings`, before `Retry` (#81).
- Web and desktop: a waiting approval says how long it has waited (#81).
- Web and desktop: a conversation you open again offers `Retry` when its last run failed. The
  desktop now also says there how the last run ended (#81).
- Hosts with pricing (**053**): `PricingRate` takes two optional rates, `cache_read_rate` and
  `cache_write_rate` (ADR 0033, #41). Without one, those tokens cost the input rate. LoopPlane
  still ships no prices.
- `TokenUsage.cache_write_tokens`: the tokens written to the provider's prompt cache, 0 where
  none is reported. An event stored before has no such field and reads as 0. Telemetry counts
  it as `cache_write` in `loopplane.tokens`. There, `cached` and `cache_write` are parts of
  `input`, which goes up for Anthropic: do not add them together.
- Hosts with a summary model (**042**): `RuntimeConfig.compaction_summarizer_id` is its id in
  `pricing_table`, so that its summaries count towards the USD caps.

### Changed

- CLI: a tool call that was not allowed now says what refused it: a permission rule, a hook,
  plan mode, the network setting or the tool's limit. Before, a rule and a hook shared one
  sentence (#42).
- Web and desktop: the closed row of a failed tool says why in a few words, such as
  `Blocked by a permission rule`, `Blocked by a hook` or `Exit code 1` (#42). A refusal by a
  hook that was stored earlier, or is read again later, says `Not allowed`.
- Anthropic (**020**, **040**): `input_tokens` is now everything that was sent, as it already is
  for OpenAI and Gemini; `cached_tokens` and `cache_write_tokens` are parts of it (ADR 0033,
  #41).
- The pre-turn cost guard (**068**) counts the estimated input at the higher of the input rate
  and the cache write rate.

### Security

- A JSON Schema that comes from a request or from an MCP server can no longer make the host open
  an address or a file. A `$ref` may lead only to a place in the schema itself or to a published
  JSON Schema draft; any other reference makes the check fail. LoopPlane now needs
  `jsonschema` 4.18 or later. The check of an MCP tool's structured content by the MCP SDK no
  longer takes place; LoopPlane does not read that content.

### Fixed

- Web: a request that the host refuses only after its sender logged out no longer logs the next
  person out, and no longer puts the sender's message into that person's message box.
- Desktop: when the local runtime stops while the app is writing to it, the window says so and
  offers `Restart`. Before, it could end in an uncaught error of the app (#96).
- Desktop: `Restart` works again after a start that the runtime refused. Before, the button did
  nothing (#96).
- Desktop: after a restart, late output of the run that was lost is no longer added to the next
  reply, and no longer marks the run that is going on as disconnected (#96).
- Desktop: the local runtime ends without a traceback when its first input line is valid JSON
  but no request (#96).
- Hosts with a monthly USD cap (**062**, **063**): a write to the usage ledger that hangs no
  longer holds a run up. The run goes on with the warning that the ledger is unavailable, and the
  cost stays in the totals of the message and the conversation. `FileUsdLedger` and
  `SqliteUsdLedger` now write in a worker thread and not on the event loop (#41).
- Hosts with child runs (**043**, **048**, **049**, **050**): when an exception ends a child run,
  the log names the class of the exception and the module and line that raised it. Its message is
  left out, and the model and the events see the same sentence as before.
- Windows: tool results and conversations in the file store also work when the storage folder has
  a long path. Before, a result could not be stored below a folder of 174 characters or more, and
  one that was there was reported as missing; conversations had the same limit at 213 characters.
  What is stored does not change. The desktop app still needs a shorter profile path (#34).
- USD caps and costs with Anthropic (**055**, **063**): cache writes were not counted at all,
  and cache reads cost nothing, so a cap allowed more spending than it said (#41). Both are
  counted now, at the input rate unless you give their own rates. What was spent before is not
  computed again.
- USD caps and costs with a summary model (**042**, **055**): its summaries were in no cap and
  no total. With `compaction_summarizer_id` and a price they are counted, and a run whose
  summary crosses a cap ends before the main model is asked. Without them a warning says that
  the summary is not counted, and the budget state shows as partly unpriced.
- USD caps and costs with child runs (**043**, **048**, **049**, **050**, **055**, **063**): what
  a child run spent was in no total of the run that started it and not in the monthly ledger, so
  a conversation could spend far more than its caps allow (#41, ADR 0034). All of it is counted
  now, at any depth, and a crossed cap stops the parent and its child runs.
- The monthly USD cap (**063**) no longer ends a run because of last month's total. This happened
  when a new month had begun and the ledger could not be reached or answered late.
- Conversations (`host.session()`, `host.resume_session()`) no longer offer the model the tools
  for background tasks, schedules, swarm and worktrees (**048**–**051**). They were offered when
  the host had set the caps, but every call failed with `not enabled for this run`. They work in
  `host.run()`, as before. The guide says where they work and that the work ends with the run.
- A search that finds nothing no longer reads as a success (#42). In the CLI, `web_search`,
  `grep`, `search_files` and `glob_files` end as `nothing found`. The web and the desktop app
  now show `No matches` for `web_search` too, in the language of the window.
- Desktop: the app starts more reliably on a busy computer (#93). The local runtime answers
  sooner, and each new attempt to start it now gets more time (7, 15 and 30 seconds). Before,
  every attempt had 7 seconds and started from nothing, so all three could fail. A runtime
  that never answers is now reported after about one minute, not half a minute.
- Desktop: when the local runtime stops during a run, the ending of the run now says that and no
  longer asks you to check your connection and the model provider (#96).
- Desktop: a window that is reloaded after the local runtime stopped shows `Restart runtime`
  again. Before, it said `Starting` and never went on. A runtime that stops while the window
  opens is no longer shown as ready (#96).
- Desktop: after you remove the model provider in Settings, the line that replies are
  placeholders shows only once the runtime was started without one. Until then, the replies
  still come from that provider (#96).
- Desktop: why the local runtime did not start is now said in Traditional Chinese too. The
  window follows the language you chose there, and the error boxes before the app closes follow
  the language of the computer (#96).
- `run_command` (**052**): Stop and the time limit of a call now end everything the command
  started, not only its shell, and the call returns at once. Before, a program the command had
  started kept running, and Stop took effect only when it ended by itself (#96). A program that
  made itself independent, such as a daemon, still goes on.
- Hosts with USD caps (**055**, **063**): once the per-session or the monthly cap is used up,
  a new message no longer costs another turn. The run ends as `budget-exceeded` with no model
  call (#41). The turn that crosses a cap still runs to its end. A monthly ledger that does
  not answer within five seconds before a run lets the run go on, with a warning.
- CLI (**017**, **038**): a plan that you did not approve ends as `not approved, still in plan
  mode` and no longer as `success` (#55).
- CLI (**017**): `resume` says which conversation it opened: its id, its name and its number
  of messages (#55).
- `/cost` in the CLI, the web and the desktop app (**065**): with a model that has no price it
  no longer says `session: 0`, which read as free. It says that the cost is unknown, or that a
  part is not counted (#41).
- Web: when the host cannot be reached at log in, the login card now says so and what to do
  next, and you stay on it instead of getting into an app that cannot work. A refused token is
  now reported there at log in too. A kept message is still there for the next login (#85).
- Desktop: a step that was still open when its run ended no longer says `Running` and says
  `Cancelled`, also when the run failed or ended elsewhere. A run that ends for a reason the
  window does not know now says `Failed` in the header too, as in the rest of the window (#86).

## [0.9.0] - 2026-12-31

In the desktop app you can let one conversation change files without asking each time, a new
conversation is named after its first message, and reloading the window no longer leaves a
conversation stuck. There is no new numbered unit. The release extends released ones, mainly
the workspace tools (**095**) and the desktop app (**078**).

**Read this before you upgrade:**

- Clients that read events: `approval-requested` and `approval-resolved` each have one new
  field, `session_grant_offered` and `file_changes_granted`. A client that refuses unknown
  fields has to accept them.
- Hosts: file changes ask as before unless you set `file_change_grant=True`.
- Desktop app: the first message of a new conversation is now also stored as its name.

### Added

- Desktop app (**078**, **095**): you can let one conversation change files without asking
  each time (ADR 0031, #60). Allow a write or an edit for the conversation, and later ones go
  through, also in later messages, until you take it back or close the conversation. Linking
  the folder to another place or reloading the window ends it too. Files that may run by
  themselves still ask every time: everything in a folder or file whose name starts with a
  dot, `package.json`, `Jenkinsfile` and `azure-pipelines.yml`.
- Hosts that use `workspace_tools` (**095**): `WorkspaceToolsConfig(file_change_grant=True)`
  makes the same possible, and `Session.revoke_file_change_grant()` takes it back. It is off by
  default, and then every change asks as before. Two event fields come with it:
  `session_grant_offered` on `approval-requested` and `file_changes_granted` on
  `approval-resolved`. Both are null when the option is off. A resumed session asks again,
  unless `resume_session(..., continues=session)` names the open session that it follows on
  from; `Session.file_changes_granted` says whether the permission is on.
- Maintainers: the packaged smoke (**078**) refuses a package whose sidecar cannot load the
  SDK of a provider.

### Changed

- Maintainers: packaging the desktop app (**078**) needs one approval, on the pull request at
  hand (ADR 0030). Before, the `delivery` job failed on every new pull request. The repository
  variables `LOOPPLANE_DESKTOP_BOOTSTRAP_*` and `LOOPPLANE_DESKTOP_FINAL_*` are no longer
  read, and a release now goes through a pull request with a green `delivery` run.

### Fixed

- Web and desktop app (**025**, **078**): an approval that arrives late in a run is shown from
  its top. Before, the activity column could stay further down, with the buttons in view and
  the file and its changes above the edge.
- Desktop app (**078**): the conversation list, the tab and the header show the stored name of a
  conversation. Before, every conversation was shown as "New conversation", also a named one.
- Desktop app (**078**): a new conversation is named after its first message, as in the web app.
  Conversations that are already there keep the name they have.
- Desktop app (**078**): reloading the window lets go of the conversations it had open and
  stops the run that was going on (#180). The window then opens that conversation, and a note
  after its last message says that the run was stopped and that the change waiting for approval
  was not made. Before, the lists stayed at "Loading…" and nobody could answer the approval, or
  the next conversation was refused as busy. A reload also no longer shows "Set up a provider"
  when one is set up. The menu of the installed app no longer offers Reload and Force Reload.

## [0.8.0] - 2026-12-29

Stop ends a run at once, the desktop app shows your conversations without waiting for the
provider's SDK, and a waiting approval no longer hides the conversation in a narrow window.
There is no new numbered unit. The release corrects released ones, mainly structured
output (**045**), the web (**011**, **025**), the desktop app (**078**) and the CLI (**079**).

**Read this before you upgrade:**

- Hosts that pass an output schema to a session: `submit` now raises `ValueError` when the
  model does not say that it takes a schema, or when the schema is not valid. What to do:
  - Anthropic and Gemini do not take one: leave the schema out, or handle the error.
  - Ollama: if your model takes a schema, create it with
    `ollama_model(..., supports_structured_output=True)`. Before, the schema was sent
    without this.
  - A model adapter of your own that uses the schema: add a method
    `supports_structured_output()` that returns `True`.
- Web API clients: a message with a schema can now get 400, or an `error` message on the
  live channel, when the web was told that the model takes a schema and the host's model
  does not say so.
- Model adapters of your own: Stop now cancels `stream_turn` while it waits for the
  provider. Close your connection in a `finally` block.

### Changed

- A session now refuses an output schema as a run does: `submit` raises `ValueError` before
  the turn when the model does not take a schema or the schema is not valid (#65). A host
  that passed a schema to a session with such a model, the Anthropic and Gemini adapters
  among them, now gets the error. On the web this also holds when the web was told that
  the model takes a schema and the host's model does not say so.

### Fixed

- In a window narrower than 900 px, a waiting approval or question leaves the conversation
  readable and keeps every button in view (#153). The conversation goes to your last message.
  Until you answer, earlier tools, touched files, the cost line and the options under the
  message box are not shown. In a short window a long file path is shortened from its start, so
  the file name stays; press the path to read all of it.
- Web: in a window narrower than 900 px, a line now separates the Activity button from the
  conversation under it. Text cut at that edge looked as if the button covered it.
- Stop ends a run at once, also while the model is quiet (#161). The run went on until the
  model sent its next part, which could take minutes. On the web, the stopped conversation
  could not be opened again until then. What was received before Stop is kept as before, and
  the connection to the provider is closed. The model that writes the summary when older
  messages are shortened is stopped in the same way.
- Desktop: the list of conversations and the folder block say that they are loading until the
  runtime answers, and say so when they could not be read. Before, they said there was
  nothing. One list that fails no longer hides the other, and an older answer no longer
  replaces a newer one (#107).
- With a provider set, the desktop app shows your conversations at once. It waited until the
  provider's SDK had loaded, often 10 to 30 seconds after each start. The SDK now loads in the
  background, and only a message sent before that waits for it. With OpenAI, OpenRouter and
  Ollama the first message no longer holds up the rest of the app either (#94).
- Web: a refused output schema on the live channel is answered with an `error` message;
  before, it ended the connection (#65).
- Web: when only the host's model lacks schema support, the answer says so instead of
  "permission mode unavailable" (#65).
- The terminal says what to do next (#55). `sessions` with an empty `--store` no longer
  says to configure one. An unknown command points to `/help`, and `/quit` and `/exit`
  say to type `quit`. The first permission request of a conversation explains the
  answers, and a question without options says to type one. `python -m loopplane.cli`
  now runs.

## [0.7.0] - 2026-12-28

An earlier conversation can be read, continued and branched on the web, also after a
restart of the server (ADR 0029). There is no new numbered unit. The release extends
released ones, mainly the web host (**011**), session fork on the web (**074**), the
checkpoint stores (**021**) and resumable events (**058**).

**Read this before you upgrade:**

- Clients that read events: the number of an event goes on rising when a conversation is
  opened again, and jumps to a much higher value there. Keep it in a 64-bit integer.
- Going back to an older version: empty the event replay store first.
- Web API clients: `sequence` in `POST /v1/sessions/{id}/fork` is now the `position` of a
  message, and a number that names nothing gets 400.
- Hosts with a checkpoint store of their own: add `write_new_session`, or conversations
  in it cannot be forked.
- Forks made by older versions stay empty.

### Added

- An earlier conversation can be read again on the web, also after a restart of the server
  (ADR 0029). It shows what was said and when, the tools and results of each run, and which
  runs were stopped, failed or were cut off. Old records hold no cause of a failure, no
  duration of a tool and no name of an uploaded file.
- An earlier conversation can be written in again on the web: type and send, and it is opened
  again with everything that was said (ADR 0029). The page says before you send that the
  message goes on in the same conversation, marks where it was opened again, names the model
  when another one answers, and shows the cost and the token total as counted from then on.
  If it cannot be opened right now, the page says why and your text stays in the box.
- `POST /v1/sessions/{id}/open` opens a stored conversation again for its owner and answers
  `{session_id, model}`, also when it is open already. It waits up to five seconds for an
  earlier run that is still ending; after that it answers 409. In Python:
  `loopplane.webapi.ReopenedSession` and `LoopPlaneHost.working_scope`.
- `GET /v1/sessions/{id}/messages` answers with the stored messages of one conversation, to
  its owner only: `{open, running, stored, items}`. It opens nothing and needs no free run
  slot. In Python: `LoopPlaneHost.list_session_messages` and `LoopPlaneHost.is_running`.
- A branch of a conversation on the web shows which conversation it comes from, with a link
  back, has a mark in the list, and a line where the new part begins (ADR 0029). An earlier
  conversation that is only being read can be branched too.
- `CheckpointStore.write_new_session(records)` writes a whole new conversation or nothing
  (ADR 0029). A store of your own without it goes on working, but its conversations cannot be
  forked. In Python: `ForkRefusedError` and `ForkUnsupportedError` in `loopplane.host` and
  `loopplane.controller`.

### Changed

- Selecting a conversation on the web that the server does not hold open no longer ends with
  "this conversation has ended" over an empty page; it shows the conversation.
- Stop on the web no longer ends the conversation for good: the message box is free at once,
  and the next message opens the conversation again. A server that stores no conversations
  still says that it has ended.
- When a conversation is opened again, its cost and a cost limit per conversation start from
  zero, and permissions given "for this conversation" are asked for again. The monthly limit
  goes on counting.
- The event numbers of a conversation go on rising when it is opened again (ADR 0029).
  They counted from 1 again before, so a client that came back with its last number got
  nothing of the new answer, and a full replay store dropped every new event. The numbers
  have no gap while the conversation stays open; a conversation that is opened again goes
  on at a much higher number, so keep them in a 64-bit integer. The shape of the events is
  the same, so their `schema_version` is too. If you go back to an older version, empty the
  event replay store.
- `POST /v1/sessions/{id}/fork`: `sequence` is the `position` of a message from
  `GET /v1/sessions/{id}/messages`, and `0` means every finished run (ADR 0029). A number that
  names nothing, a run that has not ended and a server that stores no conversations answer
  400. They answered 200 with an empty conversation before.
- Desktop RPC: `session.history` gives each message its `position`, `session.fork` takes it as
  `source_sequence`, and a refused fork is the error `fork_refused`.

### Fixed

- A conversation whose process was killed inside a tool call can be resumed more than once
  (ADR 0029). From the second time on, the model got the replacement result after a later
  message instead of right after the call, and providers refuse such a history. This also
  applies to the CLI and the desktop app.
- After a run that was killed, a message that was stopped before any answer no longer stays
  in the model's context.
- Forking a conversation copies what was said, up to the end of the chosen answer, with the
  tool results and stored files (ADR 0029, #152). The new conversation was empty before, and
  the model knew nothing of the first one. This applies to the web, the desktop app and
  `fork_session` in Python. The copy stands alone: either conversation can be deleted without
  the other. Its cost starts from zero. Forks made by older versions stay empty.
- A message or a title with one of the characters U+2028, U+2029 or U+0085, which come along
  when text is pasted from some documents, is no longer lost when a conversation kept in
  files is read again. It was in the file all the time, so older conversations show it
  again too. A live channel of the web that is connected again no longer fails on it (#164).
- Fork on the web and on the desktop opens the new conversation, and says why when none was
  made.

## [0.6.1] - 2026-12-24

Contains the fix for GHSA-8m35-9fcc-x556, which affects web hosts on 0.5.0 and 0.6.0.
There is no new unit. The release corrects and improves released ones, mainly the web
host (**011**, **085**), automatic compaction (**041**), the desktop app (**078**) and
the CLI (**079**).

**Read this before you upgrade:**

- `loopplane run` exits 1 when the run did not complete normally, and 130 after
  `Ctrl-C`. It exited 0 before.
- Hosts that answer approvals in code: the answer must be `True` or `False`. Any other
  value now refuses the call.
- Web API clients: 409 now means only "busy". A conversation that is gone gets 404, an
  unexpected failure 500.
- Desktop: a backup that holds a result over 64 KiB, and a profile restored from it,
  cannot be used by 0.6.0 or older.

### Added

- `RunActiveError`, a `RuntimeError`, in `loopplane.host` and `loopplane.controller`:
  raised when a run or session is already active, so a caller can tell "busy" from any
  other failure.
- `MCPToolAdapter.lost_connections` names the servers that were connected and whose
  connection has ended since. The adapter can be connected, called and shut down from
  any task (#147).
- You are told when earlier messages were shortened. The terminal prints a line with
  the number of messages before and after (and the estimated size when it is known);
  the web and desktop apps show the notice "Earlier messages were shortened" once per
  run. `/compact` says how much it did, for example "compacted: 23 messages became 6"
  (issue #40).
- The web and desktop activity column shows the runtime's warnings: a spending or
  monthly limit that is not applied, a message that was not sent, an answer that was
  not used, a damaged or repaired conversation record, each once per run. A message a
  rule blocked shows the rule's reason on the run's ending, and the desktop header
  says it was blocked instead of cancelled (issue #46).
- A run says why it ended (ADR 0026). `run-terminated` gains an optional `cause`
  code, null when the reason says everything or the cause is not known; the five
  reasons and the schema version are unchanged, and no provider text is carried.
  The Anthropic, OpenAI-compatible and Gemini adapters name a rejected key, an
  unknown model, a rate limit, a busy provider, a lost connection, a billing
  problem, and a reply that was cut off or declined; the loop names a conversation
  that is too long and a prompt a hook blocked. A host's own model can raise
  `ModelFailure` with a `cause` or set `TurnEnd.finish`, `RunOutcome.cause` returns
  it, and the CLI prints a sentence with the next step. The CLI also prints one when
  a run used all the turns it was allowed.
- The CLI says why a tool failed (a refused permission, a rule or hook, a path
  outside the folder, a file that was not read first, a command's exit code, a
  timeout) and when an output was cut for the model. The phrases are the CLI's own;
  the tool's error text is still not shown (issue #42).
- Web: a sent message names the files that went with it. They leave the composer when the
  message appears and come back when sending fails, also after a login that a refused token
  made necessary (issue #50).
- Web: starred conversations are listed first, in a group of their own (issue #50).

### Changed

- **Behavior change for web API clients:** 409 now means that something is busy, and
  nothing else. A second message during a run gets 409 (it was a 500). A conversation that
  was stopped or deleted gets 404, and any other failure while a conversation opens a 500
  with "internal error" (it was a 409). `POST /sessions/{id}/resume` leaves a conversation
  that is already open as it is.
- Desktop: conversations are written through one open database connection, and an
  ordinary message no longer waits for the disk, so the next answer after Stop starts
  sooner. What was written survives any end of the app itself. After a power failure
  the last messages of a conversation may be missing (ADR 0027, #134).
- `SqliteCheckpointStore` has a `close()`, and `LoopPlaneHost.aclose()` calls it. A host
  without a storage authority writes as before. A host that supplies its own storage
  authority gets the new mode: one process, one thread, and always `aclose()`. Its
  child hosts (spawned agents) still open the file for each operation.
- Web: a title in the conversation list takes up to two lines, and its buttons no longer
  cover it. A new conversation is named after the first 80 characters of its first message;
  it was 40 (issue #50).
- **Behavior change for scripts:** `loopplane run` now exits 1 when the run did not
  end with `natural-completion`, or ended with a cause (a cut off or declined
  reply). It always exited 0 before. `chat`, `resume` and `remote` are unchanged.
- **Behavior change for scripts:** `loopplane run` stopped by `Ctrl-C` exits 130 and
  prints `[interrupted]`; it exited 0 before (#88).
- **Behavior change for embedding hosts:** an approval answer with a value of another
  type than declared refuses the call, from an `on_approval` handler and from
  `Session.answer_approval` alike. `allow` must be `True` or `False`: any value Python
  counts as true ran the tool before, the text `"no"` and a coroutine that was not
  awaited included (issue #117).
- The size estimate that starts automatic compaction counts tool results, tool inputs
  and earlier summaries, not only plain text, so a conversation made mostly of tool
  results is shortened before it reaches the model's limit. With very large tool
  results this can happen on almost every turn, and a configured summary model is
  called each time. The spending check before a turn uses the same estimate, so a run
  with large tool results can stop at its cost limit earlier than before (issue #40).
- A summary model's text is kept together with the short excerpts of the earliest
  messages instead of replacing them; a later summary replaces the earlier one.

### Fixed

- Web: a failure while a conversation is opened, used or closed stays with that
  conversation, and the person who opened it always gets an answer
  (GHSA-8m35-9fcc-x556).
- Web: the live channel of a conversation that was stopped or deleted answers "not found",
  and nothing runs.
- Web, with `admission=`: `POST /runs` and `POST /runs/events` name the reason when the
  host is busy or a permission mode is not offered.
- Desktop: deleting a conversation waits up to 3 seconds when another program, such as a
  virus or content scanner, has just opened its files. It failed at once before. When the
  files stay in use, the dialog says so and the conversation keeps its project. Any other
  failed delete is shown there too; before, nothing was shown (#148).
- Desktop: a backup with large tool results can be restored into a profile folder with a
  longer path: every path that the restored files fit in works. When it does not fit, the
  app says so before anything is changed (#149).
- Desktop: the app starts again after it was ended in the middle of a write. Start-up
  first finishes or undoes that write, then checks the profile (#134).
- Web and desktop: the transcript keeps following a reply while it streams. It stops only
  when you scroll up yourself, and follows again when you return to the end. A table in a
  reply is drawn row by row, no longer half built (issue #50).
- Web: a file attached while a reply is running is no longer dropped when the reply ends
  (issue #50).
- Web: an ended conversation without messages shows its notice under the header, without
  the greeting of a new conversation. In any ended conversation the message box looks
  unavailable and its text stays readable (issues #50, #52).
- The theme control shows the theme in use, not the other one. The web app shows a model by
  its display name where the host gives one (issue #52).
- MCP: a connection that breaks, a server that cannot be reached or answers with an
  error, and the closing of an old connection no longer cancel the task that opened
  it. In the desktop app that ended the sidecar, also with a healthy server: connecting
  it and sending a message before the app was started again was enough. Each connection
  now has a task of its own. A call whose connection ends answers at once with "external
  server connection lost"; it used to wait for good. Settings shows such a server as
  disconnected without its tools, and the next new conversation connects it again
  (#147).
- A conversation is not compacted again when that would free nothing, and if the
  provider still says it is too long the run ends at once with that reason. Skill
  descriptions are no longer missing from the request right after a summary model
  shortened the conversation (issue #40).
- A run no longer loses the message that started it when earlier messages are
  shortened: the newest message a person wrote stays word for word. It used to be cut
  to 80 characters or, after three older messages, to nothing. A task given in an
  older message is still shortened like the rest (issue #40).
- Stopping a run after its messages were shortened no longer leaves a tool call
  without its result, which made the provider refuse the next message (issue #40).
- Deleting a session while a message is running stops that run and leaves nothing
  behind. The run used to write its last records after the delete, and through the
  desktop or the host API it went on working with no way to stop it. The running
  message now ends as cancelled with an empty history; the web API answered 500
  (#138).
- Web: `POST /v1/sessions/bulk-delete` stops a live session before it deletes it, as
  the single delete does. It used to answer 500, and its host refused every new
  session with 409 afterwards (#136).
- After a stop, the same conversation is asked for permission and questions again.
  Every later call that needed approval used to be denied until the conversation was
  reopened (CLI, desktop, host API; #133). Closing a session now also ends a request
  that is still open; the run used to wait for an answer nobody could give.
- CLI, `Ctrl-C` (#88): at an idle prompt it now ends `chat` and `resume`; the process
  used to stay until Enter was pressed. During a turn no more of the reply is
  printed, and a stopped tool call shows `cancelled` instead of `failure`.
- `glob_files` with a pattern that leaves the folder (`../*`, an absolute path) is
  refused before anyone is asked, not after the person said yes. A pattern that
  goes through a folder that does not exist and then leaves (`nosuch/../../*`) is
  now refused too; it used to answer "no files match" (#118).
- OpenAI, OpenRouter and Ollama: a tool whose name the API does not accept (every MCP
  tool, `<server>:<tool>`, or a name over 64 characters) no longer makes the request
  fail. The adapter sends a safe name and maps it back, as the Anthropic one already
  did; events and approvals keep the original name (#102).
- Desktop: the session line says "Host default" instead of `host-default`, the
  values under Agent controls read as words ("Unknown", not `unknown`), and a new
  conversation whose folder is gone suggests relinking it instead of asking about it
  (issues #110, #111).
- The Gemini adapter no longer treats a rate limit (429, `RESOURCE_EXHAUSTED`) as a
  context overflow, so a rate limit no longer compacts the conversation and retries.
- A tool call whose arguments did not arrive complete (cut off at the output
  limit, or not a JSON object) no longer runs with empty input. The Anthropic and
  OpenAI-compatible adapters mark the call, and the Gateway fails it with a
  validation error before any hook, approval or execution, so the model can send
  it again. The Anthropic adapter now yields a turn's tool calls together, just
  before the turn ends.
- What a person approves is what runs, nested values included: host code that edits an
  approval request or a `tool-call-started` event in place no longer changes the input
  of the waiting call. Both events carry their own copy (issue #117).
- An error while asking for an approval (an event sink that raises, a replacement
  broker with an older signature) refuses that one call with "approval handler
  raised" instead of ending the run, and a warning diagnostic names the tool. The
  other calls of the same batch go on. A yes given before the error does not count
  (issue #117).
- An `on_approval` handler that returns nothing refuses the call; the run used to wait
  forever. A `reason` that is not text no longer ends the run (issue #117).
- An approval request or a question that fails or is cancelled no longer stays pending
  (issue #117).
- Desktop: a new conversation is in the list as soon as you send its first message.
  The list used to say "No conversations yet" for several seconds while the first
  one was already running (#109).
- Desktop, Settings > Capabilities (#59): the list is there without a conversation
  open, says when it is still loading, and stays while it is refreshed. An item that
  is not available reads "Unavailable", not "Runtime unavailable".
- Desktop (#108): a message that cannot be sent at that moment stays in the message
  box instead of disappearing, and opening a conversation with the keyboard no
  longer loses your place in the list.
- Desktop, in English: a step cancelled while it waited for you says "Cancelled
  while waiting for your answer." instead of "reviewer disconnected" (#33).
- Desktop: the app starts again after a tool result over 64 KiB (a large file, command
  output or web page), and such a conversation can be backed up and restored. The app
  also starts when a stored result is missing, damaged or left over, for example after
  it was ended while a tool ran; it used to refuse for good (ADR 0028, #144). A backup
  that holds a result over 64 KiB, and a profile restored from it, cannot be used by
  0.6.0 or older. A backup still fails when a stored result is missing, damaged or left
  over; deleting the conversation it belongs to makes it work again.

## [0.6.0] - 2026-12-22

### Added

- **084** MCP interactive OAuth (`loopplane.adapters.mcp`, `loopplane.host`,
  `apps/desktop`) — opt-in authorization-code flow for HTTP/SSE MCP servers through
  host-owned browser/callback and token-store seams, with a bounded human wait,
  single-use state validation, fail-closed unattended refresh, and refresh-token
  write-back. Desktop owns the system browser and OS-encrypted persistence outside the
  portable profile; the renderer, backups, events, and public errors receive no token
  material. Static bearer tokens, Web, `stdio`, and `websocket` behavior are unchanged;
  there is no new dependency, migration, schema change, or default change
  (ADR 0019).
- **085** Distributed host-pool admission (`loopplane.webapi`) — opt-in cluster-scoped
  principal grants so two web/API workers cannot run the same principal twice or
  multiply in-flight / outstanding-work caps. Default `create_app(admission=None)` is
  unchanged; fail-closed if the store cannot confirm a take; in-memory for tests,
  optional Postgres via `loopplane[postgres]`. Existing 409/429 phrases; no Event Bus,
  Gateway, `_active`, extra, or default change. Cluster-wide fair turn scheduling
  remains deferred (ADR 0020).
- **086** Cluster fair-turn (`loopplane.fairness`) — opt-in cluster-scoped model-turn
  permits so already-admitted principals interleave starts across web/API workers.
  `PlatformFairness(..., turn_permits=)` is default-off; store failure degrades to
  the local 072 scheduler. Optional Postgres via `loopplane[postgres]`. No
  `create_app` argument, extra, Event Bus, Gateway, or `_active` change. Weighted
  tiers and live run migration remain deferred (ADR 0021).
- **087** Weighted tenant turns (`loopplane.fairness_weighted`) — opt-in
  model-start shares for continuously ready tenants, with hard active and
  consecutive caps. In-process memory coordination; Postgres coordination is
  isolated from the 086 permit store and degrades to local FIFO on outage.
  No new extra, `create_app` argument, Event Bus, Gateway, or default change.
  Moving an in-progress turn between workers remains deferred.
- **088** Worker drain handoff (`loopplane.webapi`) — opt-in `begin_drain` /
  `end_drain` on one admission coordinator. A draining worker refuses a new
  hold with the existing capacity response and does not cancel a hold that
  already started. A peer can accept that person after the grant is released.
  No new phrase, route, event, checkpoint field, extra, or default.
- **089** Container command sandbox (`loopplane.tools.container`) — opt-in
  `DockerCommandExecutor` on the existing command seam. No network, a read-only
  root, all capabilities dropped, no privilege escalation, an empty environment,
  and only the working directory mounted. It needs `loopplane[docker]` and a
  local image, and it does not pull or fall back to the host. The default
  executor is unchanged. No event, checkpoint field, termination reason, route,
  or `create_app` argument (ADR 0022).
- **090** Subagent fan-out cap (`loopplane.host`, `loopplane.context`) —
  opt-in `max_subagent_fanout` limits how many `spawn_subagent` children one
  root run may start, including descendants. The next root run starts a new
  count. Unset counts nothing, so a host that only sets `max_subagent_depth`
  is unchanged. `0` denies every spawn. A denial uses one fixed sentence and
  does not echo the task. Background, schedule, and swarm keep their own caps;
  child hosts they start share this run's counter. No event, checkpoint field,
  route, extra, or existing default.
- **095** Desktop workspace tools (`apps/desktop`, `loopplane.host`,
  `loopplane.gateway`, `loopplane.loop`, `loopplane.controller`,
  `loopplane.context`, `packages/cowork-presentation`) — a desktop conversation
  with a bound folder now offers the model `read_file`, `glob_files`,
  `search_files`, `grep`, `write_file`, `edit_file` and `ask_user`, confined to
  that folder; a conversation with no folder is offered no tool. Write and edit
  ask every time, and read and search never do. Approval and question answers
  are processed while the run is in flight, and the dialog has a "Stop run"
  button that cancels the run. The approval dialog shows the tool, the path
  relative to the folder and the change, and opens with focus on Deny. With no
  folder bound, one line above the composer says that file tools are off and
  offers to bind one; if the folder becomes unusable, the line names it and
  offers "Relink folder". A workspace may no longer be the desktop profile
  folder, a folder that contains it, or a folder inside it. Opt-in:
  `RuntimeConfig.workspace_tools` (default `None`), `workspace_bound` on
  `host.session` and `host.resume_session`, and one optional gateway keyword
  and listing method, so other hosts are unchanged. The desktop sidecar still
  imports no tool or gateway module; no event, checkpoint field, desktop
  request method or gateway stage order changes. Command execution, web tools,
  MCP tools and a permission-rule screen are not offered (ADR 0023).
- **096** Desktop workspace tools polish (`apps/desktop`,
  `packages/cowork-presentation`) — in the desktop window every finished tool
  step reads one of five outcomes (Completed, Refused by you, Refused: outside
  the folder, Failed, Cancelled) in English and Traditional Chinese, and the
  Traditional Chinese window translates the runtime's reasons while keeping
  paths, tool names and numbers as written. A bound folder can be removed from
  the sidebar; its files are not touched, and file tools turn off until a
  folder is selected or bound. A new folder is named after the last part of
  its path, numbered when the name is in use. A folder that disappears from
  disk is shown as missing within seconds, without a message: the window polls
  one new read-only desktop request, `workspace.probe`, which takes no lease,
  writes nothing and returns no path. The question dialog takes one answer, and
  both decision dialogs keep Tab inside. The shared presentation package gains
  opt-in props only; the web app, the runtime's wording, events, checkpoints
  and every existing desktop request are unchanged, and there is no new
  dependency or default change.

- `loopplane.approval.PolicyAsk`, a `PolicyDeny` subtype for a call that needs
  a person; `loopplane.gateway.ToolPrecheck`, an optional protocol beside
  `ToolAdapter` that lets a tool refuse a call before anyone is asked; and an
  optional `effective_input` on the `approval-requested` event, set only when a
  hook changed the input (ADR 0024). The event schema version is unchanged.

- The web and desktop windows follow the operating system's light or dark theme
  until the person picks one (#72).
- Web: the login screen says why a token was refused and what to do next, and
  keeps the message the person was sending (#79, #49, #85).
- Desktop: a **Restart runtime** button when the local runtime stops after it was
  ready (#58).
- `loopplane.cli.ModelConfigurationError`, raised by `select_model` for a
  `LOOPPLANE_MODEL` value that cannot build a model (#54).

### Changed

- **The approval comes last, on the input that will run** (ADR 0024), for every
  host. The Tool Gateway now runs the `before_tool_use` hook, then the policy,
  then the tool's precheck, then the approval. A built-in file write outside the
  working scope, over a file changed since it was read, or in plan mode is
  refused with its reason and no approval request, and two policies that both
  ask make one request. A run with no hook and no asking policy is unchanged.
  - **For hook authors:** `before_tool_use` now also fires for calls that the
    policy, the precheck or the person then refuses; use `after_tool_use` for
    calls that ran. The policy judges the input a hook wrote, so a rewrite can no
    longer pass a rule that denies it, and it can turn a call the policy would
    deny into one it allows. That input appears in the approval request
    and in any event replay store, and a token in it can expire while the person
    decides. Editing a nested value of the payload in place no longer changes the
    call, unless a hook of the same call returns a modification.
  - **For direct callers of the policies:** `HumanApproval` and `rule_dsl_policy`
    return `PolicyAsk` instead of asking. Outside the Tool Gateway, or in a
    combinator that knows only allow and deny, that is a deny, also with a
    reviewer attached. `all_of` evaluates the policies after an ask, so a budget
    or quota policy there may count a call the person then refuses.
- **091** Web chat stage (`apps/web`, `packages/cowork-presentation`) — the empty
  conversation is a centred stage, and a started one keeps the composer at the
  foot of a reading column. No runtime, route, or event change in 091–094.
- **092** Web chat surface — a quieter sidebar, one composer card, and a
  transcript without standing speaker labels.
- **093** Web column calm — the remaining console chrome leaves the conversation
  column.
- **094** Web transcript lines — tool calls, reasoning and run endings render as
  lines instead of pills and cards.
- Web approval dialog shows the tool input above its buttons; a long input
  scrolls inside its own block and the buttons stay visible.
- Web tool rows record what the person did: a denied call reads "Denied by
  you" (distinct from a failure), an answered question shows the answer, and
  an opened row shows input and result.
- Web: after Stop the conversation leaves the running state at once and the
  composer is disabled, with a "Start a new chat" action.
- `POST /v1/uploads` — the 413 response gains an additive `max_bytes` field
  with the store limit; `detail` is unchanged.
- Built-in file tools, for every host (095): `search_files`, `grep` and
  `glob_files` no longer leave the working scope through a directory link or
  descend into one (a link named explicitly inside the scope still works).
  A file operation that fails reports a fixed reason chosen from the error
  class instead of operating-system text or a host path, and a scope refusal
  is one fixed sentence that does not repeat the input. `read_file` and
  `edit_file` refuse content that is not valid UTF-8 with one fixed sentence.

- **New look for the web and desktop windows** (#71–#79) — an icon rail, a
  conversation list grouped by day, the conversation, and an activity column that
  holds the run state, one entry per tool call, the files a run read or changed,
  the ending and the inspection details. Settings opens beside the rail. The
  words on screen are Conversation, run and folder. No route or event changed.
- **Approval and question are docked in the activity column** (#76), in place of
  the dialogs that the 095 and 096 entries describe, so the conversation stays
  readable while they wait. "Always allow this session" now reads "Allow for this
  conversation". Escape on a question leaves it waiting, with a way to answer it
  or stop the run (#21, #103).
- **A stop now cancels the running tool** (`loopplane.gateway`), for every host: a
  call the cancel reaches is recorded as failed, with the reason "cancelled before
  the tool finished" and no output, so the next turn no longer uses its result.
  Work that already runs in a thread can still finish in the background (#68).
- **CLI: `LOOPPLANE_MODEL` that cannot build a model is an error.** The command
  names the value and exits with code 2 instead of answering with the demo model.
  An unset or blank value still uses the demo model (#54).
- CLI: the approval prompt shows the tool name only, not a summary of its input,
  in `chat` and `remote` (#67).
- Web: a message that is a single `/word` is never sent to the model; a command
  from the palette runs, and any other shows a notice (#47). A question or a plan
  takes one choice (#51).

### Fixed

- Repo-wide defect sweep (runtime, storage, tools, CLI, webapi, desktop,
  web): session metadata writes on a loaded session no longer collide with
  the next turn's records; a failed host start no longer leaves the host
  marked active; the file ledger, event-replay store and memory store write
  through a temp file and replace; httpx timeouts report as timeouts; the
  remote CLI splits SSE frames on newlines only; uploads are read
  incrementally and rejected past the store limit; the desktop sidecar is
  killed on shutdown after a protocol failure.
- Web client called the global `fetch` as a method, so a real browser sent no
  `/v1` request at all.
- Web: starting a new chat, reloading, or opening another conversation ends
  the session the page holds, so the next message can open one; a 409 names
  the cause and offers one action; a conversation is named from its first
  message.
- Web: catalog and session routes answer for the selected model host; a
  rejected upload says why and names the limit; delete uses a themed dialog;
  search keeps the open conversation findable; settings explain a disabled
  Save; a model error is one line with Retry; remaining English strings in
  the zh-TW interface are translated.
- Local jail limit test asserted a Windows-only error on every platform.
- `write_file`, `edit_file` and `notebook_edit` write the exact UTF-8 bytes of
  their text. On Windows they translated newlines, which turned CRLF into
  CR CR LF and made the next edit fail as stale. `edit_file` also no longer
  rewrites a file that is not valid UTF-8 with replacement characters.
- Desktop (095): quitting with an approval or question dialog open no longer
  hangs. The run ends as cancelled, nothing is written, the sidecar finishes
  teardown even when the app has stopped reading, and the quit waits at most two
  seconds for the MCP authorization flush instead of forever. A refresh token
  rotated during a run that is still active at quit may not be saved, so that
  MCP server may need authorizing again on the next start.
- Desktop (095): a bound folder that was removed or renamed no longer ends
  every reply in "Disconnected". A plain message is still answered, and the
  window names the folder and offers "Relink folder".
- Desktop (095): saving the profile or the workspace bindings no longer fails
  now and then on Windows when another process briefly holds the file; the
  rename is retried a few times within a fixed limit.
- Desktop (095): closing a conversation pane while its run waits on a dialog
  now ends that run as cancelled instead of blocking later requests until the
  app quits.

- Anthropic: MCP tools no longer make every request fail with HTTP 400. Tool names
  the API does not accept are mapped to safe ones on the wire and back; events and
  approvals keep the original names (#39).
- `loopplane remote`: a dropped stream is retried in the middle of a turn, the
  command exits after it gives up, a submit that fails while the server is
  reachable is reported at once, and a refusal shows the host's reason (#67).
- Limits fail closed (`loopplane.fairness`, `loopplane.webapi`, `loopplane.tools`):
  losing a turn or admission lease that is already held ends the work that held it,
  also where 086 and 087 degrade when a new permit cannot be taken. The local jail
  refuses to run a command when a required resource limit cannot be applied.
- Desktop: a slow or crashed runtime start is retried up to three times, and the
  final message names the cause (#57). A follow-up message, a new conversation and
  a switch back no longer end in "Disconnected", and one launch is no longer
  limited to seven messages.
- Desktop: a past conversation shows its text again, also after a relaunch (#20),
  and a message sent after binding a folder can use that folder (#87).
- Desktop: a provider that comes from the environment is shown as such (#56, #106).
- Desktop: a folder cannot be removed during a run, and writing a backup no longer
  blocks the window (#22, #25). Backup and restore retry a file that Windows
  briefly holds (#101), and a system clock change no longer expires a
  restore that is waiting for confirmation.
- Desktop: wording, conversation titles, tool cards and zh-TW refusal reasons
  (#23, #31, #32, #62).
- Web and desktop: bold text in Chinese, Japanese and Korean replies no longer
  shows literal asterisks (#84).

### Security

- **Run events and outcomes stay with their own run** (`loopplane.host`) — a run
  that was stopped while its tool could not be interrupted, such as
  `run_command`, could send its late events, including the tool's output, to the
  next session on the same host and overwrite that session's outcome. This
  affected web hosts whose users share one host, and two sessions of one user.
  Each event, approval request and outcome field now goes only to the run that
  produced it. `RunOutcome.consumer_failures` lists the failures of one run and
  no longer adds up over the submits of a session. No event, checkpoint, route
  or option changed (ADR 0025, GHSA-wchx-64g2-f738).
- Artifact retrieve and metadata return not-found unless the reference is
  the store's own generated form, so a reference with separators cannot
  reach another session's files.
- Upload info and read accept only the generator's alphabet, which also
  closes a drive-relative reference on Windows that escaped the store root.
- A failed or cancelled JWKS refresh counts toward the minimum refresh
  interval while the cache is fresh.
- MCP OAuth state comparison works on UTF-8 bytes, so a non-ASCII state is
  rejected with the public-safe authorization error.

## [0.5.0] - 2026-08-22

Twenty additive, presentation, and remediation units (064–083) extend the
v0.4.0 platform line toward cost transparency, richer host UX, document-capable model
content, platform hardening, and web parity. The cost-governance arc gains **queryable
spend** (064) and a **pre-turn predictive cost guard** (068); host UX gains
**backend-semantic slash commands** (065) and **named permission modes** (066); the content
model gains **document / PDF input** (069) and Gemini **thought-signature round-trip**
(070); the platform line gains **JWKS refresh hardening** (067), a **durable event replay
store** (071), and **per-tenant platform fairness** (072); a **code-review remediation**
pass hardened CI and public-safety seams (073); and the web app reaches **live-channel
parity** (074), **first-class capability management** (075), durable/principal-safe
capability settings (076), host-owned Web Agent Controls (077), an accessible responsive
presentation refactor (080), and a security-focused delivery remediation (081). Beyond the
web line, Desktop becomes independently installable and reaches cowork (078) then full
capability parity (083); the terminal reaches CLI/remote parity (079); and the repository
itself is made ready to be public (082). Every
configurable runtime addition remains
default-off; the runtime core and the event schema are unchanged (no `SCHEMA_VERSION`
bump), and the only content-model changes are the additive extensions recorded in ADR
0011. Eight ADRs recorded the boundary decisions: **0011** (DocumentBlock content model,
units 069–070), **0012** (durable event replay store), **0013** (platform fairness),
**0014** (pre-turn cost guard), **0015** (desktop cowork boundary), **0016** (desktop
provider credentials), **0017** (sidecar command registry), and **0018** (the CLI as a
consumer of the outward web contract).

### Added

- **064** Cost surfacing (`loopplane.webapi`) — owner-scoped, read-only cost queries:
  `GET /v1/sessions/{id}/cost` and `GET /v1/cost/monthly`, host passthroughs
  (`session_cost`, `monthly_spend`), and a `BudgetChecker.session_spent` accessor, so a
  host/UI can see accumulated USD before a `budget-exceeded` termination (the 053/062
  tail of G21/G22).
- **065** Backend-semantic slash commands (`loopplane.commands`) — `/cost`, `/model`,
  `/memory`, and `/compact` answered by the host (CLI REPL interception plus
  `POST /v1/commands`) without a model round-trip, via a fail-safe `CommandRegistry`;
  commands are host UX and do not pass through the Tool Gateway or Event Bus (gap G14).
- **066** Named permission modes (`loopplane.governance`) — a single
  `RuntimeConfig.permission_mode` option (`acceptEdits` / `bypassPermissions` /
  `dontAsk` / `plan`) expanding to preset rule sets over the 039 permission DSL
  (`PERMISSION_MODES`, `permission_mode_ruleset`); deny-wins is preserved and the default
  (`None`) is byte-identical (gap G10).
- **067** JWKS refresh hardening (`loopplane.webapi`, `loopplane[oauth]`) — a bounded
  negative-kid cache, a cross-request refresh throttle
  (`jwt_authenticator(refresh_min_interval=…)`), and single-flight refresh so an
  unknown-kid spray cannot amplify JWKS fetches against the upstream IdP (056 follow-up).
- **068** Pre-turn cost guard (`loopplane.budget`) — estimate a turn's cost before the
  model call (`estimate_request_tokens` plus a configurable
  `RuntimeConfig.pre_turn_max_output_tokens` output bound) and refuse a likely-overage
  turn, reusing the existing `budget-exceeded` reason; default-off and fail-open
  (ADR 0014, extends ADR 0005).
- **069** Document block (`loopplane.model`) — PDF / document input as a new
  `DocumentBlock` content type with native Anthropic and Gemini mappings; adapters
  without document support fail safely before provider submission instead of guessing a
  conversion (gap G24; ADR 0011).
- **070** Gemini thought-signature round-trip (`loopplane.model`,
  `loopplane.adapters.gemini`) — an optional, absent-by-default `provider_signature` on
  tool-call content so native Gemini multi-turn tool use preserves and replays per-call
  `thought_signature` instead of relying on the validator-skip sentinel (037 tail;
  ADR 0011).
- **071** Durable event replay store (`loopplane.webapi`) — an `EventReplayStore`
  protocol keyed by `(session_id, sequence)` with File / SQLite / Postgres backends, so
  `Last-Event-ID` SSE reconnects survive process restarts and multi-worker deployments;
  opt-in — the 058 in-memory ring remains the default (G23 tail; ADR 0012).
- **072** Platform fairness (`loopplane.fairness`) — per-tenant quota and fair in-process
  scheduling of model-call capacity above the 061 per-principal host pool; over-quota
  requests receive a public-safe 429 / SSE rejection; default-off, in-process slice only
  (G20 tail; ADR 0013, extends ADR 0009).
- **073** Code-review remediation — remediation of the 001–072 code review: locked
  `uv sync` / desktop CI gates with `apps/web/**` path coverage, normalized public-safe
  MCP / `web_fetch` errors, `web_fetch` response and cache size limits, and a Spec Kit
  task-drift audit; no runtime schema, event, or public-API change.
- **074** Web parity foundation (`loopplane.webapi` + `apps/web`) — an additive WebSocket
  live channel (bidirectional assistant output / tool progress / approval / abort, with
  reconnect replay) beside the existing REST + SSE contract, backend-owned contract
  fixtures generating a deterministic `generated.ts`, and modern session management
  (draft sessions, model preference, star / fork / search / bulk-delete).
- **075** Web capability management (`loopplane.webapi` + `apps/web`) — first-class
  management of memory, skills (including import), MCP configuration,
  projects / workspaces, schedules, and model defaults from the web UI over new
  owner-scoped `/v1/capabilities/*` routes, extending the 027 read-only inspection into a
  read-write settings surface; the browser still never collects provider credentials.
- **076** Web capability management hardening (`loopplane.host`, `loopplane.webapi`,
  `apps/web`) — durable hashed owner-scoped capability state, shared read-only host
  capabilities, principal-safe runtime activation, managed MCP reconnect, independent
  bilingual Settings, catalog-only model defaults, a host mutation gate, and public-safe
  failures, while preserving the existing Gateway/Event Bus/checkpoint contracts.
- **077** Web Agent Controls (`loopplane.host`, `loopplane.webapi`, `loopplane.governance`,
  `loopplane.budget`, `apps/web`) — adds an owner-scoped safe execution-posture projection,
  optional host-approved one-run permission selection, mutable plan-state reporting through the
  existing approval path, authoritative exact session/monthly cost and enum-only budget posture,
  structured bounded non-image upload handoff, metadata-only context/artifact references, and
  deterministic localized follow-up suggestions with zero hidden work. Browser defaults remain
  read-only/empty, `bypassPermissions` is never selectable, explicit deny remains authoritative,
  and Event Bus/checkpoint/Gateway/persistence/default/dependency contracts are unchanged.
- **078** Desktop cowork parity (`apps/desktop`, `packages/cowork-presentation`,
  `loopplane.host`) — brings the Desktop app to cowork parity with Web and makes it
  independently installable. Extracts the cowork surface into the first-party
  `@loopplane/cowork-presentation` package that both apps render from through their own
  adapters; adds a JSON-RPC V1 stdio protocol whose sidecar negotiates before composing the
  Host; adds OS profile ownership with validated generations, projects and chooser-bound
  workspaces, multi-pane single-active interactive leases, a checkpoint audit view, and an
  unencrypted-by-disclosure portable backup whose archive excludes unsent drafts and
  credentials, with a validate/commit/cancel restore lease. Delivery moves to four scripts
  behind a third external-human Stage-C review: one tokenized verifier that emits a bounded
  descriptor, two token-free descriptor-only wrappers for the PyInstaller freeze and the
  `electron-builder` package, and a built-in .NET UI-Automation smoke that runs over a copy
  outside the checkout. PyInstaller stays a build-only dependency, absent from
  `pyproject.toml` and `uv.lock`. Web outward contracts, the Event Bus, checkpoint records,
  Gateway invocation, and every default are unchanged.
- **079** CLI/remote parity (`loopplane.cli`, `loopplane.commands`) — gives the terminal
  host one continuing conversation with terminal-side approvals and questions, a mid-turn
  interrupt, and four more shared slash commands carrying a remote-safety classification,
  then adds a remote-control bridge that drives a running web/API host as an ordinary
  client. Additive throughout: no new dependency, no event or record schema change, no
  outward contract change, and `apps/` untouched. Two review rounds found three defects the
  green gates had missed, all fixed at the root with a test that fails without the fix: a
  cross-principal disclosure through `POST /v1/commands` (the ownership gate held a
  hardcoded command list that silently omitted the two session-scoped commands this unit
  added, and now reads `CommandRegistry.session_scoped_names()` instead), an interrupt
  branch a real Ctrl-C never reaches, and a client read timeout that ended any realistic
  remote turn. Recorded in **ADR 0018**: the unit makes the CLI a third consumer of the
  outward web contract, which the boundary document had not said.
- **080** Web frontend visual refactor (`apps/web`) — presentation-only responsive
  conversation shell, full-page modular Settings, adaptive inspection, local accessible
  icons, bilingual chrome, and keyboard/focus/live-region, high-zoom, forced-color, and
  reduced-motion hardening without backend, dependency, public-contract, or default
  changes.
- **081** Web capability delivery remediation (`loopplane.host`, `loopplane.webapi`,
  `apps/web`) — rejects structurally unsafe browser-managed MCP endpoints before
  persistence, retires stale principal-scoped adapters through existing lease-safe Gateway
  primitives, adds an optional default-`None` principal-aware allowed-context provider,
  exposes action-driven safe shared details, and removes the legacy mutable Settings
  surface. The maintainer-approved public host MCP upsert/delete methods are now async;
  HTTP routes and JSON envelopes remain unchanged.
- **082** Open-source release readiness (repository tooling, governance, documentation, and internal refactoring) —
  tag-triggered release automation (`.github/workflows/release.yml`: validate → build →
  publish → release) gated by a standard-library-only release-sync validator
  (`scripts/release_sync_check.py`) that fails closed when a `vX.Y.Z` tag,
  `loopplane.__version__`, the validly dated `CHANGELOG.md` section, or its referenced
  unit statuses on the agent board disagree; PyPI **trusted
  publishing** (OIDC, no long-lived token, idempotent re-runs) that stays inert until the
  maintainer turns dry-run mode off; distribution-metadata validation (`twine check`) in
  CI; a human-gated release runbook (`docs/release-process.md`); `GOVERNANCE.md`,
  `.github/CODEOWNERS`, and a contributor hazard map in `CONTRIBUTING.md` covering the
  deliberately kept compromises; and five thematic capability guides under `docs/guides/`
  indexed from the documentation README, kept honest by an offline docs link-contract
  test; a default-deny import matrix with file-scoped exception enforcement (US5); the
  WebAPI route-router refactor with its outward contract unchanged (US6a); and an
  test-debt refresh (US7). The unit's architecture-audit refresh was **declined** when it
  landed: it was written against a base predating units 078, 083, and 079, so adopting it
  would have replaced a snapshot that declares its drift with one silently missing three
  shipped units; the reason is recorded in `docs/architecture/ARCHITECTURE_AUDIT.md`. No
  outward contract, schema, dependency, or
  default change.
- **083** Desktop capability parity (`apps/desktop`, `packages/cowork-presentation`) —
  gives the Desktop operator the controls the Web operator already had: session and monthly
  cost visibility, per-session model selection without a relaunch, management of MCP
  servers, skills, memory, schedules, workspace contexts and the model default, and host
  slash commands in the composer. No runtime change of any kind — every capability was
  already a public `LoopPlaneHost` method, so the unit is a sidecar projection, an IPC
  surface, and the extraction of Web's six settings panels into
  `@loopplane/cowork-presentation` behind service ports; the `src/loopplane` diff is empty.
  Delivered over **ADR 0016** (one-step catalog model switch) and **ADR 0017** (the sidecar
  admits `loopplane.commands`). Attachments, login, multi-principal scoping, and a native
  application menu are explicit non-goals.

## [0.4.0] - 2026-06-21

The capability-to-platform line — twenty additive units (044–063) closing the gap-analysis
backlog and growing LoopPlane from a single-tenant harness toward a multi-tenant platform.
Tier-1 agent capabilities (todo, structured output, notebook edit, a keyless search
provider), Tier-2 autonomy (background tasks, scheduling, agent messaging/swarm, worktree
isolation), Tier-3 execution-safety & cost (sandboxed `run_command`, pricing, file undo),
and the headline **G22 cost-governance + Tier-4 platform** arc: per-message/session and
**durable per-user-monthly USD budget caps**, an **OAuth/JWT verifier**, **SSE + WebSocket
MCP transports** and **MCP resources**, **resumable SSE reconnect**, a **PostgreSQL
checkpoint backend**, **per-principal concurrency**, and the **durable USD ledger**. Every
unit is additive, default-off, and byte-identical when unconfigured — the runtime core, the
content model, and the event schema are unchanged (no `SCHEMA_VERSION` bump). Nine ADRs
recorded the boundary decisions: **0002** (background execution), **0003** (agent
messaging), **0004** (command-execution isolation), **0005** (USD budget enforcement),
**0006** (resumable SSE), **0007** (MCP resources), **0008** (Postgres checkpoint —
sync thread-bridge), **0009** (per-principal host pool), **0010** (durable USD ledger +
monthly cap). Two new optional extras: `loopplane[oauth]` and `loopplane[postgres]`.

### Added

- **044** Agent todo tool (`loopplane.tools`) — a `todo_write` Internal-Tool-Adapter tool
  (set-the-whole-list, per-session, metadata-only) for tracking multi-step work (gap G1).
- **045** Native structured output (`loopplane.model`) — model-native `response_format` /
  JSON-schema constrained output where the provider supports it (gap G3).
- **046** Notebook edit (`loopplane.tools`) — a `notebook_edit` tool for Jupyter cells (gap G2).
- **047** Reference search provider (`loopplane.tools`) — a bundled keyless `web_search`
  provider so `web_search` works out of the box (gap G4).
- **048** Background tasks (`loopplane.tools`) — agent-facing create/get/list/stop/output
  for long-running work; a per-run supervisor (Tier-2 autonomy; **ADR 0002**).
- **049** Agent scheduling (`loopplane.tools`) — agent-facing create/get/list/cancel that
  wraps the in-process scheduler to fire child runs (Tier-2).
- **050** Agent messaging & swarm (`loopplane.tools`) — dispatch + a per-member message
  inbox over a separate registry (messages are NOT events; Tier-2; **ADR 0003**).
- **051** Worktree isolation (`loopplane.tools`) — an opt-in per-task git worktree
  (default-off; public-safe relative paths; shielded teardown; Tier-2).
- **052** Sandboxed command execution (`loopplane.tools`) — an injectable `CommandExecutor`
  seam; a POSIX `LocalJailCommandExecutor` (rlimits + env-scrub + a wall-clock timeout);
  default = the verbatim host executor (byte-identical); Windows → `ConfigError` (Tier-3
  G11; **ADR 0004**).
- **053** Server-side pricing (`loopplane.pricing`) — a pure `PricingTable.cost`
  (`TokenUsage → USD` Decimal), unwired by default (Tier-3 G21 Phase A).
- **054** File undo (`loopplane.tools`) — an `undo_file` tool over per-session pre-edit
  snapshots (Tier-3 G16).
- **055** USD budget caps (`loopplane.budget`) — in-loop per-message / per-session USD
  enforcement (reusing 053's pricing) that terminates a run with a new `budget-exceeded`
  `TerminationReason` (additive within the schema version; **no `SCHEMA_VERSION` bump**);
  stop-after-overage; fail-soft on an unpriced model; default-off (G22 Phase B; **ADR 0005**).
- **056** OAuth/JWT verifier (`loopplane.webapi`) — a host-supplied `jwt_authenticator`
  behind the unit-022 `Authenticator` seam (JWKS + iss/aud/exp/nbf, pinned asymmetric algs,
  claim → `Principal`), behind a new import-guarded `loopplane[oauth]` extra; default
  `DENY_ALL` unchanged (Tier-4 G18).
- **057** MCP SSE + WebSocket transports (`loopplane.adapters.mcp`) — two additional client
  transports alongside stdio + http, reusing the SDK's vendored clients; no new dependency
  (Tier-4 G12 A/B).
- **058** Resumable SSE (`loopplane.webapi`) — a bounded per-session ring buffer + an SSE
  `id:` line (the event sequence) + `Last-Event-ID` replay (merge-based, deduped); default-off
  byte-identical; in-memory variant (Tier-4 G23; **ADR 0006**).
- **059** MCP resources + host-token auth (`loopplane.adapters.mcp`) — resources surfaced as
  Gateway-routed synthetic tools (returning existing `TextBlock`/`ImageBlock`; no new content
  type) + a config-supplied `Authorization: Bearer` token on http/sse (Tier-4 G12 C/D;
  **ADR 0007**).
- **060** PostgreSQL checkpoint backend (`loopplane.checkpoint`) — a third `CheckpointStore`
  reusing `records.py` behind a new import-guarded `loopplane[postgres]` extra; the sync
  `CheckpointStore` Protocol + File/SQLite backends are unchanged (the sync thread-bridge);
  default backend stays File/SQLite (Tier-4 G19; **ADR 0008**).
- **061** Per-principal host pool (`loopplane.webapi`) — an optional `TenantHostPool` above
  the host so different principals run concurrently while each principal's host keeps its
  sequential invariant; per-principal in-flight caps; default single-host byte-identical
  (Tier-4 G20-A, the additive isolation slice; **ADR 0009**).
- **062** Durable USD ledger (`loopplane.ledger`) — a new package: a `UsdLedger` Protocol
  keyed by `(principal_id, month)` with an atomic cross-session increment, + File/SQLite/
  Postgres backends (Postgres `ON CONFLICT … RETURNING` is the cross-process-safe path; exact
  `Decimal`); pure storage (G22 Phase C; **ADR 0010**).
- **063** Per-user-monthly USD cap (`loopplane.budget`) — extends 055's `BudgetChecker` with
  an optional monthly dimension over 062's ledger (`record_turn` async; reuses the
  `budget-exceeded` reason — no `SCHEMA_VERSION` bump); fail-open on a ledger outage;
  enforced on create + resume; default-off byte-identical (G22 Phase C; **ADR 0010**).

## [0.3.0] - 2026-06-19

Two additive follow-on units after the 0.2.0 agent-capability line: a **FAIL-SAFE**
optional cheap-model compaction summarizer (042, Tier-3 efficiency) and **model-driven
one-shot subagent spawning** (043, Tier-2 autonomy). Both are additive and reuse-first —
the runtime core, the agent loop, the content model, and the event schema are unchanged
(no `SCHEMA_VERSION` bump).

### Added

- **042** Optional cheap-model compaction summarizer (`loopplane.loop`) — an additive,
  default-`None` `RuntimeConfig.compaction_summarizer: ModelBoundary | None`. When set, a
  **FAIL-SAFE** async overlay asks it to summarize the just-dropped span into the existing
  `SummaryMarkerBlock`; **any** failure (exception, `ContextOverflowError`, an
  `anyio.fail_after` timeout, or empty output) falls back to the mechanical `compact_history`,
  so a run is never broken. Default `None` is byte-identical; the loop turn-cycle,
  `compact_history`, the content model, and the event schema are unchanged. Committed after
  the v0.2.0 tag (ships in the next release).
- **043** Model-driven one-shot subagents (`loopplane.tools` / `loopplane.context` / `loopplane.host`) —
  an additive, opt-in `spawn_subagent` **Tool-Gateway** tool (a new `SpawnSubagentAdapter`) that lets the
  model delegate a focused sub-task: it runs **one** bounded child agent through the **existing** Phase-3
  `loopplane.engineering.run_loop` (the same seam unit-013's host-driven coordinator composes — **no
  agent-loop, orchestration-core, gateway-pipeline, or event-schema change**) and returns the child's
  **final assistant text** to the parent. SAFE under a **hard recursion-depth cap**: an additive
  `RunContext.subagent_depth` (default 0; a child runs at parent + 1) and a configurable
  `RuntimeConfig.max_subagent_depth` (default `1`); the tool **DENIES** a spawn (a normalized error, **no**
  child run started) once `subagent_depth >= max_subagent_depth`, so subagents cannot nest without bound
  (default `max_subagent_depth = 0` registers **no** tool — feature off, byte-identical to today; a host
  sets it to `1` to enable exactly one level). A failing /
  over-running / empty-answer child is **contained** (a normalized, public-safe error to the parent — never
  a raw exception; the parent run continues), mirroring the 013 fail-safe coordinator. The child's events
  are **captured** (driven with no live sink) and surfaced only as metadata-only aggregation (reusing 013's
  `aggregate_events`) — never re-emitted onto the parent's live bus (VI). An optional `allowed_tools`
  restricts the child to a least-privilege subset of the parent's tools. Enforced at the Gateway (V); no new
  dependency, no frontend, no ADR. A Tier-2 autonomy unit. Agent-to-agent messaging, swarm / peer
  coordination, and persistent / named / background subagents are deferred.

## [0.2.0] - 2026-06-19

The agent-capability line: a single, additive sprint that grows what a LoopPlane
agent can do — Tier-1 capabilities (033 file tools, 034 web tools + network
governance, 035 OpenAI-compatible providers, 036 multimodal image input settled by
the project's first ADR, 037 native Gemini), Tier-2 workflow depth (038 plan mode,
039 a declarative permission rule DSL), and Tier-3 cost/efficiency (040 Anthropic
prompt caching, 041 configurable auto-compaction). Every unit is additive and
reuse-first: the runtime core, the content model, and the event schema are
unchanged (no `SCHEMA_VERSION` bump).

### Added

- **033** File-tool parity (`loopplane.tools`) — three additive baseline tools on the Internal
  Tool Adapter, reachable only through the Gateway and confined to the run working scope:
  `edit_file` (surgical unique-string replacement reusing the `write_file` stale-write guard),
  `glob_files` (filename pattern matching), and `grep` (regex content search with
  `content` / `files_with_matches` / `count` output modes). `search_files` is unchanged; no new
  dependency, no frontend, no ADR. First unit of the Tier-1 agent-capability sprint (033–036).
- **034** Web tools (`loopplane.tools` / `loopplane.governance` / `loopplane.host`) — two additive
  **NETWORK** tools on a new Web Tool Adapter, reachable only through the Gateway: `web_fetch`
  (fetch an http(s) URL to readable text, with a per-session in-memory cache) and `web_search` (run
  a query through a **host-injected** `SearchProvider` — LoopPlane bundles **no API key** and **no
  provider**; unconfigured → a clear normalized error, never a crash). Network egress is gated by an
  additive `ToolDescriptor.network` flag (default `False`; only the two web tools set it) and a
  `network_policy` decider that **denies network-flagged tools unless the host opts in**
  (default-deny / opt-in via `RuntimeConfig.allow_network`), composed through the **existing**
  decide-stage combinators (`safe_failure(all_of(...))` — deny-wins + fail-closed) in
  `_build_decider` — **no new gateway stage**. Every failure (bad/non-http(s) URL, timeout,
  transport error, missing `httpx`, raising provider) is a normalized `ErrorOutput` with no leaked
  secret/transport internal (V, VII). `httpx` is promoted to a declared **optional extra** (`net`),
  imported lazily; the core install gains no required dependency. Deterministic offline tests
  (mocked transport + stub provider) plus an opt-in, secret-gated live fetch; existing tools /
  descriptors / policies unchanged. No frontend, no ADR. Second unit of the Tier-1
  agent-capability sprint (033–036).
- **035** OpenAI-compatible providers (`loopplane.adapters.openai_compat`) — two additive model
  providers that **reuse** the unit-020 `OpenAIModel` + chat-completions mapping unchanged, differing
  only in the client `base_url`: `openrouter_model` (OpenRouter — brokers 100+ models incl.
  Claude/Gemini/Llama behind the OpenAI wire format, injected key) and `ollama_model` (a local
  Ollama endpoint, no key — placeholder + overridable `base_url`). No new dependency (rides the
  existing `openai` extra; the SDK is imported lazily), so the package imports without it and is
  tested offline (a fake `openai` module asserts the base_url / key wiring). They register as model
  hosts like the OpenAI host, so the existing `/v1/models` selector lists them with no frontend
  change. **Native Gemini (direct Google API) is deferred** to a follow-up — reachable via
  OpenRouter today. Third unit of the Tier-1 agent-capability sprint (033–036).
- **036** Multimodal input (`loopplane.model` / `loopplane.adapters.{anthropic,openai,openai_compat}` /
  `loopplane.host` / `loopplane.webapi`) — image input end-to-end, settled by the repository's first
  ADR (`docs/adr/0001-multimodal-content.md`). Image content was already modeled and contract-safe
  (`ImageBlock` is in `ContentBlock`/`OutputBlock`, round-trips through the event schema, and maps to
  Anthropic/OpenAI — OpenRouter/Ollama inherit via the OpenAI mapping), so **the content model and the
  event schema are UNCHANGED** (no `SCHEMA_VERSION` bump; ADR D1). The unit wires the existing upload
  path (028) into the model at the web edge: an optional `RunRequest.uploads` (`UploadRef`) whose image
  uploads become **leading `ImageBlock`s** on the user message (a pure `webapi.multimodal.assemble_blocks`
  helper; image-type sniffing in `webapi.uploads.image_media_type`; non-image uploads stay
  `read_upload`-readable, 028). **Provider capability negotiation** is an additive, duck-typed
  `loopplane.model.accepts_media(model)` probe (the `ModelBoundary` Protocol is unchanged — not a new
  required method; ADR D5) + an `accepts_media` flag on `AnthropicConfig`/`OpenAIConfig` (default `True`)
  and the `openrouter_model` (default `True`) / `ollama_model` (default `False`) constructors; the
  web/API layer (which owns model selection, 028) rejects an image sent to a text-only model with a
  clear normalized error (HTTP 400) and `/v1/models` advertises `accepts_media` per model. A media size
  cap rejects an oversized image at the conversion point (HTTP 413; ADR D6). The content vocabulary for
  building multimodal input (`Prompt`, `ContentBlock`, `TextBlock`, `ImageBlock`) is exposed through the
  `loopplane.host` seam. **PDF (a `DocumentBlock`) is deferred** — it does not map through OpenAI
  chat-completions and would pull in binary artifact durability + a non-text gateway handoff (the ADR's
  recommended follow-up, D2/D3/D4); the artifact store and the Tool Gateway are **unchanged**. Native
  Gemini remains a separate deferred 035 follow-up. Deterministic offline tests (a scripted/recording
  model + an in-process client + a real PNG); the event serde round-trip now asserts an
  `ImageBlock`-bearing `UserInputEvent` is lossless (Constitution VI). No new dependency, no frontend.
  Fourth and final unit of the Tier-1 agent-capability sprint (033–036).
- **037** Native Google Gemini adapter (`loopplane.adapters.gemini`) — the deferred 035 follow-up: a
  **native** model-provider adapter (`GeminiModel` + `GeminiConfig`) over the **direct** Google GenAI
  API (the official `google-genai` SDK, behind a new optional `gemini` extra), distinct from the
  OpenAI-compatible OpenRouter path. Mirrors the unit-020 adapters exactly — the SDK is imported
  **lazily** inside the client factory (so the package imports without the extra), the stream is mapped
  by **duck-typing**, and the whole adapter is tested **offline with a stub client**. `gemini/mapping.py`
  maps the loop's content/tools to Gemini's `contents`/`function_declarations`/`inline_data` and decodes
  the chunk stream (`candidates[].content.parts` → text / thought→`ReasoningIncrement` / `function_call`
  →raw `ToolCallRequest`; `usage_metadata`→`TokenUsage`; one `TurnEnd`); a context-overflow signal →
  `ContextOverflowError`, every other fault → a public-safe `ModelProviderError` (no key/raw-body leak,
  reusing the shared `_model_errors`). It advertises `accepts_media()` (default `True`; Gemini is
  vision-capable — an `ImageBlock` → an `inline_data` part) and registers as a `/v1/models` host like
  the others, so the existing selector lists it with **no frontend change**. **The shared content model
  and the event schema are UNCHANGED** (no new `ToolCallBlock` field, **no `SCHEMA_VERSION` bump**, **no
  ADR**): Gemini 3 hard-requires a per-`function_call` `thought_signature` for multi-turn tool use, but
  Google's official `"skip_thought_signature_validator"` sentinel skips validation, so multi-turn tool
  use is made functional by attaching that sentinel when re-mapping a prior `ToolCallBlock` (on the part
  only — never in the `args` the gateway validates) rather than carrying a signature in the model.
  Preserving the *real* per-call signature (best cross-turn reasoning continuity) is a documented
  deferred follow-up (it would need a content-model field — a Constitution VI / ADR matter). Tool calls
  surface **raw** for the gateway (V); only normalized increments reach the loop (VI); the SDK enters
  only as a model-boundary adapter (VIII). New optional extra `gemini` (`google-genai>=1`); **no
  required** runtime dependency. Deterministic offline tests (a Gemini-shaped stub: request mapping +
  stream decoding + a tool round-trip; the shared parametrized overflow/failure/usage suites now
  exercise "gemini") + an opt-in, secret-gated live turn. The deferred follow-up from spec 035 (research
  Decision 2) and ADR 0001 (Follow-up #3).
- **038** Plan mode (`loopplane.governance` / `loopplane.context` / `loopplane.tools` /
  `loopplane.host` / `loopplane.controller`) — a LoopPlane-native **plan mode** (read-only
  investigation → human approval → execute), additive and **no ADR**, the **first Tier-2
  unit** (agentic workflow depth). A `plan_mode_policy` decide-stage decider denies any
  tool whose `ToolDescriptor.read_only` is `False` while plan mode is active, **except** a
  small allowlist (`ask_user`, `exit_plan_mode`) that must stay usable to make and submit a
  plan; read-only tools stay allowed; a **no-op** when inactive. It is composed through the
  **existing** decide-stage combinators (`safe_failure(all_of(...))` — deny-wins +
  fail-closed) in `_build_decider` — **no new gateway stage** (V). Plan-mode activity is a
  minimal per-run holder `PlanModeState(active)` carried on an additive
  `RunContext.plan_mode` field: the **single sharing channel** between the decider (which
  reads it) and a new **`exit_plan_mode`** Internal Tool Adapter tool (which flips it on
  approval) — both receive the **same** per-run `RunContext`, so no process-global state.
  `exit_plan_mode` (input `plan`, `read_only=False`, allowlisted) submits the plan for a
  human decision by **reusing the existing human round-trip** (`InteractionBroker.ask_question`,
  the same path `ask_user` uses): on **approve** it clears plan mode (subsequent non-read-only
  tools become allowed) and returns success; on **reject / no human** it leaves plan mode
  active and returns a normalized outcome — never a raised exception across the boundary (V).
  Entering plan mode is an additive, default-off `RuntimeConfig.plan_mode` flag wired through
  the controller (one additive constructor kwarg + the per-run `drive()` line — the **only**
  per-run wiring; the core agent loop / turn cycle is untouched). **No event-schema change**
  (the round-trip reuses the existing question/answer events; no `SCHEMA_VERSION` bump, VI);
  every existing tool, descriptor, and policy is unchanged. Deterministic offline tests (a
  scripted `InteractionBroker`; the governance + internal-tool harnesses). First unit of the
  Tier-2 (agentic workflow depth) line.
- **039** Declarative permission rule DSL (`loopplane.governance` / `loopplane.host`) — a
  **host-suppliable** declarative permission rule set enforced at the Tool Gateway decide
  stage, additive and **no ADR**. A host supplies an ordered `PermissionRuleSet`: each
  `PermissionRuleSpec` names a `tool` (an exact name or an `fnmatch` pattern in the **existing**
  matcher syntax, e.g. `mcp:*`), an optional `match` (a map of input-field → pattern: a
  **path-glob** for path-shaped fields — `path`/`file`/`*_path` — a **regex** otherwise, e.g.
  `{command: "^rm -rf"}`), and a `decision` of `allow` | `deny` | `ask`; a top-level `default`
  applies on no match. A `rule_dsl_policy` decide-stage decider selects the rules whose `tool`
  matcher **and** every `match` pattern match the call (`call.tool_name` + the string form of
  `call.input` fields), combines them **deny-wins** (deny > ask > allow — reusing
  `resolve_rules`' deny-wins for the name dimension), falls back to `default`, and returns the
  **existing** `PolicyVerdict`: `allow` → `PolicyAllow`, `deny` → `PolicyDeny`, **`ask` reuses
  the existing approval round-trip** (`InteractionBroker.request_approval`, the same path the
  Human Approval boundary uses) and maps the human's resolution to allow/deny — **no new
  verdict type, no new approval mechanism, no event-schema change** (the verdict model is
  binary — `PolicyAllow | PolicyDeny`; there is no `PolicyAsk`). It is composed through the
  **existing** decide-stage combinators (`safe_failure(all_of(...))` — deny-wins + fail-closed)
  in `_build_decider` — **no new gateway stage** (V). `match` regexes / path-globs are
  **compiled eagerly at construction**, so a malformed pattern is a clear config error there
  (fail-closed), never a silently-allowed call at decide time. The rules are an additive,
  default-empty, public-safe `RuntimeConfig.permission_rules` field (a tool name + patterns +
  a decision; **no secret**), coerced from a plain mapping in `from_mapping`; absent/empty →
  no DSL policy installed and existing runs are **byte-identical**. No per-run/controller
  change (`ask` reads the per-run `RunContext` the Gateway already hands the decider); every
  existing tool, descriptor, policy, and the approval boundary are unchanged. Deterministic
  offline tests (the governance helpers; a scripted `InteractionBroker` for the `ask`
  round-trip; additive assembly-wiring tests). A Tier-2 governance unit.
- **040** Anthropic prompt caching (`loopplane.adapters.anthropic`) — explicit
  prompt-cache breakpoints so repeated agent-loop turns re-read a stable request
  prefix at ~0.1x input price instead of full price; additive, reuse-first, **no
  ADR**, the **first Tier-3 (cost/efficiency) unit**. A pure, opt-in overlay
  `apply_prompt_caching(messages, tools)` in `anthropic/mapping.py` attaches
  `cache_control: {"type": "ephemeral"}` to the **stable prefix only** — the last
  tool definition (the end of the stable tools segment, which renders first) and
  the last content block of the **first** message (a stable leading-history
  prefix, gated on ≥2 messages so it is **never** the rolling tail) — emitting at
  most 2 of the Anthropic-max 4 breakpoints. A new additive
  `AnthropicConfig.prompt_caching: bool` (default **True** — caching is a
  near-pure win for repeated turns) gates it; the adapter runs the overlay only
  when the toggle is on. When **off**, the assembled request is **byte-identical**
  to the pre-caching request (the overlay is not called; `build_messages` /
  `build_tools` are unchanged, so the unit-020 mapping tests stay green and the
  off path is proven identical by a dedicated test). **Transparent to the loop**:
  caching changes only the provider request shape, not the loop's behavior or the
  normalized event stream — **no event-schema, content-model, or `TokenUsage`
  shape change** (caching is observed through the existing
  `TokenUsage.cached_tokens`, mapped from Anthropic's `cache_read_input_tokens`).
  **OpenAI / OpenRouter / Ollama caching is automatic** and needs **no request
  change** — the adapter sends no cache parameter and
  `prompt_tokens_details.cached_tokens` is already mapped to
  `TokenUsage.cached_tokens` by the existing stream decoder (confirmed + a focused
  test); Gemini's implicit caching is likewise provider-managed and out of scope.
  No new public package / `__all__` name (the toggle is a field on
  `AnthropicConfig`; the helper is a non-exported module function), so the
  unit-014 api-reference bijection stays green with no doc edit. **No change to
  the loop, runtime core, Tool Gateway, or Event Bus.** Deterministic offline
  tests (breakpoint placement / 4-max / never-the-tail / off-path byte-identity /
  purity, plus the OpenAI `cached_tokens` confirmation); any live cache-savings
  observation is opt-in (`docs/real-model-validation.md` §5). Rollback:
  `prompt_caching=False`, or revert the helper + the one adapter call. The next
  Tier-3 follow-on is **041** (configurable compaction).
- **041** Configurable proactive auto-compaction (`loopplane.host` /
  `loopplane.loop` / `loopplane.controller`) — a second Tier-3 (efficiency) unit;
  additive, reuse-first, **no ADR**. LoopPlane's prompt assembler already runs a
  proactive pre-send compaction check at the model's **full** capacity (estimate
  the assembled context via the existing `chars ÷ 4` heuristic; when it exceeds
  `context_capacity()`, run the mechanical `compact_history` once before the model
  call), plus the loop's reactive `ContextOverflowError` compact-and-retry-once
  backstop. This unit makes that proactive trigger **configurable** via an
  additive, default-`None` `RuntimeConfig.auto_compact_threshold: float | None`.
  When `None` (the default), the check compares against the **full** capacity —
  the existing behavior, so the default-off path is **byte-identical** to today.
  When a fraction `f` in `(0, 1]` is set, the check compares against
  `f * context_capacity()`, so the **existing** `compact_history` runs earlier, on
  a safety margin, before the model's limit is reached. It **reuses
  `compact_history` unchanged** (the same mechanical `SummaryMarkerBlock` /
  `SummaryDigest` digest — no new algorithm) and **reuses the existing
  `_estimate_tokens` heuristic** (no tokenizer, no new dependency; the estimate is
  a margin trigger and the reactive overflow path stays the backstop if it
  under-counts). The threshold is threaded through the same wiring as `plan_mode`
  / `allow_network` (`RuntimeConfig` → `assemble()` → `RuntimeController` →
  per-session `PromptAssembler(compact_threshold=...)`), coerced in `from_mapping`,
  and **validated fail-fast** (a non-`None` value must be a finite number in
  `(0, 1]`, else `ConfigError`); it carries no secret. **Transparent to the loop
  and the event stream**: compaction emits **no** runtime event today (it mutates
  in-memory history only; the durable stream keeps the originals via
  `replace_prefix`) and the proactive path emits none either — **no event-schema
  change, no `SCHEMA_VERSION` bump, no content-model / `TokenUsage`-shape change,
  no change to the agent loop's turn cycle, the Tool Gateway, or the Event Bus**.
  No new public package / `__all__` name (the toggle is a field on the existing
  `RuntimeConfig`; the assembler/controller gain only constructor parameters), so
  the unit-014 api-reference bijection stays green with no doc edit. The
  **cheap-model summarizer** (an optional summarizer `ModelBoundary` used during
  compaction) is **deferred** to a documented follow-on (spec 042): folding a
  model call into the compaction path adds real complexity/risk for a secondary
  benefit, and the mechanical digest already frees space. Deterministic offline
  tests (the effective-capacity math; proactive compaction at/over/under the
  threshold incl. a same-history/same-capacity threshold-vs-`None` proof;
  default-`None` byte-identity — no compaction below full capacity, the existing
  full-capacity trigger preserved above it; the reactive backstop unchanged; the
  invalid-threshold `ConfigError`; the `from_mapping` round-trip + no-secret).
  Rollback: `auto_compact_threshold = None`, or revert the assembler/controller/
  config additions → exact pre-threshold behavior.

## [0.1.0] - 2026-06-18

The initial LoopPlane line: a spec-first, embeddable agent-harness runtime and its
additive layers (units 001-013), the hook and plugin extensibility (015-016), the
CLI / web / desktop hosts (017-019), real model providers, storage, auth, and
packaging (020-024), and the web-UI build-out (025-032) — all brought to release
quality by unit 014.

### Added

- **001** Runtime foundation — the agent loop, runtime controller, dispatcher, the
  tool gateway, internal and MCP tool adapters, skill execution profiles, the
  normalized runtime event bus, memory, checkpointing, artifact storage, the
  observability overlay, and the human-approval boundary.
- **002** Host interface (`loopplane.host`) — the Host Application Interface, a
  programmatic runtime configuration object, and a reference runner.
- **003** Loop engineering (`loopplane.engineering`) — loop definitions, the loop
  controller, triggers, validators, evaluators, retry/repair, reconstructable loop
  state, and loop events.
- **004** Scheduling (`loopplane.scheduling`) — the local scheduler and trigger
  engine with an injectable clock.
- **005** Validator & evaluator packs (`loopplane.packs`) — reusable validators and
  scoring evaluators.
- **006** Human review (`loopplane.review`) — human-review workflows over the
  approval boundary.
- **007** Memory recall & knowledge (`loopplane.recall`) — recall and knowledge
  indexing as loop-aware context sources.
- **008** Advanced tool gateway (`loopplane.toolkit`) — tool discovery, registry,
  packages, manifests, versioning, and diagnostics.
- **009** Sandbox, policy & governance (`loopplane.governance`) — sandbox, path,
  permission, budget, quota, and cost policies.
- **010** Observability & debug (`loopplane.inspect`) — read-only trace, timeline,
  replay, and diagnostics data contracts.
- **011** Web/API host (`loopplane.webapi`) — the web/API host transport.
- **012** Desktop/studio host (`loopplane.studio`) — the local desktop/studio host.
- **013** Multi-agent orchestration (`loopplane.orchestration`) — subagents, a
  coordinator, delegation, and aggregated event/artifact views.
- **014** Release packaging & docs — packaging metadata, a single-source version, a
  PEP 561 `py.typed` marker, the public API reference, the getting-started guide,
  docs and examples indexes, this changelog, the release-readiness checklist, and
  CI build verification.
- **015** Lifecycle hook system (`loopplane.hooks`) — a hook registry plus eleven
  lifecycle points (pre/post tool use, prompt submit, session start/end, subagent
  start/stop, file changed, model stop) that let host and plugin code observe — and, at
  the two gating points (before-tool, prompt-submit), gate or modify — agent behavior
  without forking the runtime. In-process; honors the single Tool Gateway (V) and
  Runtime Event Bus (VI); fail-safe (a raising or unrecognized hook denies, never
  silently allows). Zero default behavior when no hook is registered.
- **016** Plugin system (`loopplane.plugins`) — a public-safe `plugin.json` manifest
  that bundles skills + namespaced MCP servers (`<plugin>__<server>`) + hooks into a
  discoverable, host-loadable unit; an enable-list gates loading (default none → zero
  default behavior). Loads through the existing skills, toolkit (008), and hook (015)
  seams with no new runtime coupling; a malformed manifest is skipped whole while the
  others still load.
- **017** CLI host (`loopplane.cli`) — a thin terminal host over the Host Application
  Interface (`loopplane.host`): an interactive REPL/chat loop, a one-shot `run` command,
  session list/resume when durable storage is configured, normalized-event rendering (no
  raw tracebacks), and an optional credential-gated real model behind a seam. Executes no
  tool itself (V) and consumes the normalized event stream (VI); adds a `loopplane`
  console entry point. Runtime core unchanged.
- **018** Web frontend (`apps/web`) — a from-scratch single-page UI over the unit-011
  web/API host (REST + SSE): live streamed chat, an event/run timeline, approval and
  question dialogs, and a session list. Written fresh with no private legacy UI (VII);
  the JS toolchain is isolated under `apps/` with its own CI gate (React + Vite +
  Vitest). No change to the Python runtime.
- **019** Desktop GUI (`apps/desktop`) — a local Electron desktop shell that embeds the
  unit-018 frontend and drives a local unit-012 studio sidecar over a bridge (no network
  server); approval/question round-trips go over the bridge; credential-free by default.
  Reuses unit-018 unchanged — launch and shell only; the runtime is unchanged.
- **020** Model-provider adapters (`loopplane.adapters.anthropic`,
  `loopplane.adapters.openai`) — real Anthropic and OpenAI adapters implementing the
  model boundary, each behind its own optional extra (`anthropic`, `openai`), with
  duck-typed stream mapping, offline stub-based tests, and an opt-in live check.
- **021** Checkpoint store backends — the checkpoint store is now a `CheckpointStore`
  interface (Protocol) with two interchangeable implementations: `FileCheckpointStore`
  (the unchanged default) and an optional `SqliteCheckpointStore` (standard-library
  `sqlite3`, no new dependency), selected via `StorageConfig(checkpoint_backend=...)`.
  Multi-user/`principal_id` and a networked database remain deferred.
- **022** Web principal authentication & per-principal session scoping
  (`loopplane.webapi`) — the web/API auth boundary now identifies the caller (a
  `Principal`) instead of only admitting/denying, and every session is scoped to the
  principal that opened it (the listing is filtered; a non-owner gets a `404`). The owner
  is recorded in the checkpoint metadata (`principal_id`) so scoping survives restarts,
  and a reference `token_authenticator` ships for dev/tests. **Breaking:** the web/API
  `Authenticator` return type changes from a bool to `Principal | None` (the unit-011
  web/API surface; embedders with a boolean verifier must return a principal or `None`).
  No new runtime dependency; the runtime core is unchanged.
- **023** Web frontend login UI (`apps/web`) — a login screen captures an access token and
  gates the single-page app over the unit-022 secured backend: the token is sent as a
  bearer credential, persisted in `sessionStorage` (cleared on tab close), and cleared on
  logout or an authorization failure (a 401 returns the user to login). Frontend only; the
  runtime and the existing unit-018 app are unchanged.
- **024** Desktop packaging (`apps/desktop`) — the Electron app can be packaged into a
  distributable installer that bundles a **PyInstaller-frozen** sidecar, so an end-user
  needs no system Python: a freeze spec, an electron-builder config, and a unit-tested
  spawn resolver that runs the bundled frozen sidecar in a packaged app and
  `python bridge.py` in development. Desktop-only; the runtime is unchanged; producing and
  signing the per-OS installer is a reserved manual / CI step.
- **025** Web agent UI (`apps/web`) — a frontend-only visual + UX overhaul of the
  single-page app into a modern agent UI: a two-pane shell (sessions sidebar + a chat
  column with a sticky header and composer), assistant **markdown** rendering (safe — no
  raw HTML), inline **collapsible tool cards** (running -> success/failure), styled
  approval/question dialogs, a run-status indicator + a **Stop** control, a non-blocking
  error banner, auto-scroll with jump-to-latest, a **light/dark theme** (persisted, system
  default), and a restyled login. The reducer now folds events into one **ordered entry
  list** so tool cards interleave with messages. Reuses the api layer + the unit-023 auth
  gate unchanged; no backend change.
- **026** Web agent signals (`apps/web`) — a frontend-only extension that surfaces three signals
  the backend **already emits** but the UI ignored: a distinct, de-emphasized, **collapsible
  thinking block** (`assistant-reasoning-increment`), **selectable question options** with a
  free-text fallback (the question payload's `text` + `options`; corrects the unit-018 `prompt`
  mis-mapping), and a **per-turn + session token-usage** indicator (`turn-completed`). Each
  degrades gracefully when its data is absent. No backend change.
- **027** Web agent inspection panels (`loopplane.host` / `loopplane.webapi` + `apps/web`) —
  additive, read-only, metadata-only inspection of the agent's capabilities/context: four
  `GET /v1/inspect/{skills,tools,mcp,memory}` endpoints (auth-gated) backed by `LoopPlaneHost`
  query methods that compose the existing skills / gateway / MCP / memory layers, rendered as a
  tabbed inspection panel in the web UI. MCP servers are derived from the `external-server:`
  descriptor source (never the config's args/url); no tool is executed and no state is mutated
  (the Tool Gateway and the Event Bus are untouched). No ADR.
- **028** Web agent model selection & file attachments (`loopplane.webapi` / `loopplane.host` +
  `apps/web`) — additive, web/API-layer, **no ADR**. A model catalog (`GET /v1/models`) of
  pre-configured single-model hosts sharing the unit-021 checkpoint root; runs/sessions accept a
  `model` id routed to the chosen host (one model per run). An upload endpoint
  (`POST /v1/uploads`, auth-gated, per-principal, size-limited) + a per-reference `UploadStore` +
  a `read_upload` Tool Gateway tool (`loopplane.host.upload_tool`) the agent calls to read a file
  on demand — transient input by id, never embedded into the content model. The composer gains a
  model selector + file attachments. The runtime, content model, Tool Gateway, and Event Bus are
  unchanged.
- **029** Web agent parity extras (`apps/web`) — frontend-only polish, no backend, no ADR:
  **i18n** (an in-house `t()` over en + zh-TW string maps, an `I18nProvider` persisting the choice,
  a `LanguageSwitcher`, with an English fallback; UI chrome localized, assistant content
  untranslated); **code syntax highlighting** (`rehype-highlight` on the unit-025 markdown, with
  theme-bound tokens + a plain fallback); a composer **command palette** (a `/` toggle-inspection
  command + `@skill`/`@tool` autocomplete from the unit-027 inspection data; backend-semantic
  commands out of scope); and a **client-side cost estimate** (the unit-026 usage × a bundled price
  table for the unit-028 model, clearly labeled an estimate, graceful when no price). Each degrades
  gracefully; the backend is untouched. With 029, the web-UI extension (025–029) is complete.
- **030** Web session management (`loopplane.checkpoint` / `loopplane.controller` / `loopplane.host` /
  `loopplane.webapi` + `apps/web`) — additive, **no ADR**, the first unit of the product-polish sprint
  (030–032). Sessions can be **renamed** and **deleted**, and the sidebar shows **titles** (not raw
  ids) grouped by recency. `CheckpointStore` gains `set_title` (append a fresh session-meta; the latest
  title wins in the listing and on rebuild) and `delete_session` (real removal), on both the file and
  SQLite backends; `RuntimeController` / `LoopPlaneHost` delegate (working with or without a checkpoint
  store). The web/API host adds owner-scoped `PATCH` / `DELETE /v1/sessions/{id}` (a non-owner → 404),
  and `SessionSummaryView` gains `last_active_at` / `created_at`. The frontend sidebar renders titles +
  Today / Yesterday / Earlier groups with a per-session rename/delete menu, and deleting the open
  session returns to an empty state. The Tool Gateway, Event Bus, and content model are unchanged.
- **031** Web message actions (`apps/web`) — frontend-only, no backend, no ADR. Each message gains
  **copy** + **regenerate** actions, and fenced code blocks gain a **copy button**: a `lib/clipboard`
  helper (the async Clipboard API + an `execCommand` fallback, never throwing); per-message Copy +
  Regenerate in `MessageList` (Regenerate sits on the latest assistant message, is disabled while a
  run is in flight, and re-runs the last user turn via the existing send path); and a code-block copy
  button via react-markdown's `pre` override (the unit-029 highlighting is unchanged). Second unit of
  the product-polish sprint (030–032); the backend is untouched.
- **032** Web interaction resilience & states (`apps/web`) — frontend-only, no backend, no ADR, the
  final unit of the product-polish sprint (030–032). The approval/question dialogs become **true
  modals** (a `Modal` wrapper + a `useFocusTrap` hook — backdrop, focus trap, Esc resolving to the
  safe default, keyboard-navigable options, focus restored on close); the connection-error banner
  gains a **Retry** that re-establishes the stream; a small **toast** system surfaces transient
  outcomes (rename / delete); and the UI gains **loading skeletons**, a **richer empty state**, and
  **first-run example prompts**. With 032, the product-polish sprint (030–032) is complete; the
  backend is untouched throughout (only unit 030 was additive backend, no ADR).

[0.8.0]: https://github.com/norton77930/loopplane/releases/tag/v0.8.0
[0.7.0]: https://github.com/norton77930/loopplane/releases/tag/v0.7.0
[0.6.1]: https://github.com/norton77930/loopplane/releases/tag/v0.6.1
[0.6.0]: https://github.com/norton77930/loopplane/releases/tag/v0.6.0
[0.5.0]: https://github.com/norton77930/loopplane/releases/tag/v0.5.0
[0.4.0]: https://github.com/norton77930/loopplane/releases/tag/v0.4.0
[0.3.0]: https://github.com/norton77930/loopplane/releases/tag/v0.3.0
[0.2.0]: https://github.com/norton77930/loopplane/releases/tag/v0.2.0
[0.1.0]: https://github.com/norton77930/loopplane/releases/tag/v0.1.0
