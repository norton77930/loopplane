# Contract: Workspace Tools and In-Run Answers

Additive to the host API and to desktop RPC v1. Nothing existing changes meaning.

## Host

- `RuntimeConfig.workspace_tools: WorkspaceToolsConfig | None = None`.
  Unset: no tool is registered and no rule is installed by this feature.
- `LoopPlaneHost.session(..., workspace_bound: bool = False)` and
  `LoopPlaneHost.resume_session(..., workspace_bound: bool = False)`.
  Omitted: the run is offered no workspace tool.
- `workspace_tools` is a config error together with `permission_rules`, with
  any named `permission_mode`, with `plan_mode`, with a non-empty
  `browser_permission_modes`, with a host tool or adapter that already
  provides one of the seven names, or with any of
  `max_subagent_depth`, `max_background_tasks`, `max_schedules`,
  `max_swarm_members` above zero.
- `ToolGateway.register_adapter(adapter, *, workspace_bound_only=False)`.
  Marks every tool the adapter describes. Omitted: unmarked, as before.
- `ToolGateway.descriptors(principal_id=None)` is unchanged.
- `ToolGateway.descriptors_for(principal_id=None, *, workspace_bound)`.
  Returns `descriptors(principal_id)`, without the marked tools when
  `workspace_bound` is false. The loop uses it for every model request.
- A marked tool called on a run that is not bound is denied by the gateway at
  the start of the decide stage, before any policy or approval request.
- `workspace_bound=True` with no `working_scope` is refused with an error.
- One-shot `run`, forked sessions and child hosts are never bound.

## Tool outcomes

| Situation | Outcome the model and the transcript see |
|-----------|-------------------------------------------|
| Workspace tool, run not bound | denied; fixed sentence telling that a workspace folder must be bound |
| Path resolves outside the bound folder | refused with one fixed sentence, `path resolves outside the working scope`; the path the model gave is not repeated |
| Listing pattern that could name a place outside the folder (a `..` part, a `:`, a leading separator or `~`, a drive or root) | refused with the same sentence when it leaves the folder or is not relative; otherwise answered without repeating the pattern |
| File operation fails in the operating system | `cannot read|write|edit|undo <path as given>: <fixed reason>`; the reason is chosen from the error class (not found, is a directory, not a directory, permission denied, already exists, or a fixed fallback) and never carries operating-system text or a host path |
| Write or edit, person approves | executed |
| Write or edit, person denies | denied; the run continues |
| Write or edit, no reviewer attached | denied |
| Bound folder removed or unreadable | refused with the fixed reason above; a plain message still completes |
| File too large | stored or truncated by the gateway with a stated reason |
| File not text (not valid UTF-8) | refused with one fixed sentence |
| Tool outside the fixed set | decided as the host decided it before; a built-in tool that is not registered (such as `run_command`) is answered as an unknown tool, with wording that differs from the not-bound sentence |

No tool listed in the fixed set is ever answered with "unknown tool" while
`workspace_tools` is set.

## Desktop RPC v1

Methods, parameters, results and error codes are unchanged. Behaviour added:

- `interaction.answerApproval` and `interaction.answerQuestion` are processed
  while an `interaction.submit` of the same subscription is in flight. Frame
  order is otherwise unchanged.
- They do not acquire the profile mutation lease as a separate mutation while
  that submit holds it. With no submit in flight they behave as before.
- The `scope` field of `interaction.answerApproval` is unchanged and both of
  its values are accepted. For a workspace tool neither value is remembered:
  the answer covers that one call and the next write or edit asks again.
- A workspace bound or changed between two messages of one conversation
  applies to the next `interaction.submit`.
- An unknown, already answered, cancelled or foreign `request_id` is refused
  and has no effect. A repeat of an accepted answer has no further effect.
- While backup or restore owns or reserved the profile mutation lease, answers
  are refused `-32004 busy`, as before.
- `mutation_id` stays required on both methods.
- `workspace.bind` and `workspace.relink` refuse a folder that is the desktop
  profile folder, contains it or lies inside it, with the existing `-32602`
  invalid-parameters error. The folder is compared by name and by file
  identity, so another spelling of the same folder is refused as well.
- A stored workspace that overlaps the profile does not open or resume a
  session: `session.createInteractive`, `session.resumeInteractive` and
  `workspace.revalidate` answer `-32006 workspace_relink_required`, and the
  reference is listed as `relink_required` until it is relinked to a folder
  that does not overlap. No refusal carries a path.
- Not covered: a share or mounted volume whose root lies inside the profile,
  and a network share that reports a different file identity for the same
  folder.

The 078 contract marks both methods as mutating. They remain so: an approval
can lead to a file change. ADR 0023 D6 records the admission rule.

## Renderer

- A conversation with no bound workspace shows one line directly above the
  composer: file tools are off, binding a folder turns them on, and the bind
  action. The line is absent when a workspace is bound. Source:
  `mockups/no-folder-line-unbound.png`, `mockups/no-folder-line-bound.png`.
- When the bound folder can no longer be used, the window shows it as
  unavailable.
- The approval dialog shows the tool name, the path relative to the bound
  folder and the change, and offers allow and deny only.
- Both strings exist in every supported locale; a missing key never shows as a
  raw key.
