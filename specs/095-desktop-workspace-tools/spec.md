# Feature Specification: Desktop Workspace Tools and In-Run Answers

**Feature Branch**: `095-desktop-workspace-tools`
**Created**: 2026-12-04
**Status**: Draft
**Input**: The desktop acceptance pass of 2026-12-04 found that every built-in tool call in the desktop app ends with "unknown tool", because the desktop runtime is built with an empty tool list. Code reading also found that an approval decision or a question answer sent during a run would wait behind that run forever; nothing can raise such a request today, so this is latent. The maintainer decided on 2026-12-04: tools are assembled behind the host layer and the desktop sidecar still imports no tool or gateway module (083 FR-016 stays); the first version offers read, search, write, edit and ask-the-user; tools exist only for a session with a bound workspace folder and stay inside it; write and edit need approval every time; an answer for the running interaction is processed during the run.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Read and search the bound folder (Priority: P1)

A person binds a workspace folder to a conversation and asks about its content. The assistant reads and searches files in that folder and answers from what it found. No approval is asked for reading or searching.

**Why this priority**: Without it the desktop app cannot look at any file, which is the reason to bind a folder at all. It is also the smallest slice that proves tools reach the model.

**Independent Test**: Bind a folder that holds a known file, ask for a fact that only that file contains, and check that the reply states the fact and the transcript shows the read as a completed tool step.

**Acceptance Scenarios**:

1. **Given** a conversation with a bound folder that contains `notes.txt`, **When** the person asks what the file says, **Then** the transcript shows a completed read step for `notes.txt` and the reply uses its content.
2. **Given** a conversation with a bound folder, **When** the assistant searches for a word that occurs in two files, **Then** the transcript shows a completed search step and the reply names both files.
3. **Given** a conversation with a bound folder, **When** the assistant asks to read a path outside that folder, **Then** the step is refused with a reason the person can read, nothing outside the folder is read, and the run continues.

---

### User Story 2 - See why tools are unavailable (Priority: P1)

A person starts a conversation without a bound folder. The window says that file tools are off because no folder is bound, and where to bind one. The assistant is offered no tools, so it does not attempt a tool call that can only fail.

**Why this priority**: Today the person sees "unknown tool" with no explanation. A conversation without a folder remains the default first experience, so it must explain itself.

**Independent Test**: Start a conversation with no bound folder, ask the assistant to read a file, and check that the window explains that tools need a bound folder and that no "unknown tool" line appears.

**Acceptance Scenarios**:

1. **Given** a conversation with no bound folder, **When** the window is shown, **Then** it states that file tools are unavailable, that the reason is the missing folder, and how to bind one.
2. **Given** a conversation with no bound folder, **When** the person asks the assistant to read a file, **Then** no tool step is attempted and no "unknown tool" text appears in the transcript.
3. **Given** a conversation with no bound folder, **When** the person binds a folder, **Then** the explanation goes away and the next message can use tools without restarting the app.

---

### User Story 3 - Approve or deny a file change (Priority: P1)

The assistant wants to write or edit a file in the bound folder. Before anything changes, a dialog names the tool, the file path and the change. The person approves or denies. On approval the change is made and the run continues. On denial nothing changes, the assistant is told the request was refused, and the run continues.

**Why this priority**: Writing is the first action that can damage a person's files. It must not ship without the approval step, and the approval step cannot work unless the answer reaches the run in progress.

**Independent Test**: Ask the assistant to create a file, approve, and check the file on disk; ask again for a second file, deny, and check that the file does not exist and the run still ends normally.

**Acceptance Scenarios**:

1. **Given** a run that requests a write to `out.txt`, **When** the dialog appears, **Then** it shows the tool name, the path `out.txt` and the content to be written, and the file does not exist yet.
2. **Given** that dialog, **When** the person approves, **Then** the file exists with that content, the dialog closes, and the run goes on to its normal end.
3. **Given** that dialog, **When** the person denies, **Then** no file is created or changed, the transcript shows the step as refused, and the run goes on to its normal end.
4. **Given** a run that requests an edit of an existing file, **When** the dialog appears, **Then** it shows what will be replaced and what replaces it.
5. **Given** two write requests in one run, **When** the person approved the first, **Then** the second still asks.

---

### User Story 4 - Answer a question from the assistant (Priority: P2)

The assistant asks the person a question during a run. A dialog shows the question and its options. The person answers and the run continues with that answer.

**Why this priority**: It shares the answer path with approvals and makes multi-step work possible, but reading and approved writing already deliver value without it.

**Independent Test**: Trigger a run in which the assistant asks a question with two options, choose one, and check that the reply reflects the chosen option.

**Acceptance Scenarios**:

1. **Given** a run in which the assistant asks a question, **When** the dialog appears, **Then** it shows the question text and every offered option.
2. **Given** that dialog, **When** the person answers, **Then** the dialog closes within one second and the run continues using the answer.

---

### User Story 5 - Cancel while a dialog is waiting (Priority: P2)

A person changes their mind while an approval or question dialog is open and cancels the run. The dialog closes, nothing is written, and the composer is ready for the next message.

**Why this priority**: A waiting dialog is the state in which a run can otherwise hang with no way out.

**Independent Test**: Trigger a write request, cancel instead of answering, and check that the file was not written, the status reads cancelled and a following message gets a reply.

**Acceptance Scenarios**:

1. **Given** an open approval dialog, **When** the person cancels the run, **Then** the dialog closes, the requested change is not made, and the status reads cancelled within two seconds.
2. **Given** a run cancelled this way, **When** the person sends another message, **Then** it gets a reply.
3. **Given** an open dialog, **When** the person closes the app, **Then** the requested change is not made, and after a restart no dialog from the earlier run appears.

---

### Edge Cases

- A path that leaves the bound folder through `..`, an absolute path, a link or a different drive is refused; the refusal names the reason and reveals nothing about what is outside.
- The bound folder is removed, renamed or becomes unreadable during a conversation: tool steps are refused with a reason, and the window shows the folder as unavailable.
- A file is too large or is not text: the step returns a clear refusal or a stated truncation, not an error with no explanation.
- The change in an approval dialog is too long to show whole: the dialog shows a bounded part and says how much is not shown; approving still applies the whole change.
- An answer arrives for a request that is no longer pending (already answered, run cancelled, run ended): it is refused and nothing is written.
- An answer names a request that belongs to another conversation or another run: it is refused.
- The same answer is delivered twice: the second has no additional effect.
- Two panes show the same conversation: only the pane that owns the run can answer; the other shows that a decision is pending.
- A backup or restore is in progress: a run cannot start (as today), so no dialog can be pending during it.
- The assistant requests a tool that is not in the first version (for example running a command): the step is refused as not available, and the wording differs from the no-folder explanation.

## Requirements *(mandatory)*

### Functional Requirements

**Tools and their scope**

- **FR-001**: A conversation with a bound workspace folder MUST offer the assistant these tools: read a file, list or match file names, search file content, write a file, edit a file, and ask the person a question.
- **FR-002**: A conversation with no bound workspace folder MUST offer the assistant no tools.
- **FR-003**: Every file tool MUST act only inside the bound folder. A request that resolves outside it, by any route, MUST be refused before anything is read or written.
- **FR-004**: Running commands, network access, tools from external servers and any tool not listed in FR-001 MUST NOT be offered by this feature.
- **FR-005**: Binding or changing the folder of a conversation MUST take effect for the next message without restarting the app.
- **FR-006**: When the bound folder cannot be used, tool steps MUST be refused with a reason, and the conversation MUST remain usable for plain messages.

**Approval**

- **FR-007**: Every write and every edit MUST wait for the person's decision before any change is made. An earlier approval MUST NOT cover a later request.
- **FR-008**: Reading, listing and searching inside the bound folder MUST NOT ask for approval.
- **FR-009**: The approval dialog MUST name the tool, the target path relative to the bound folder, and the change: the new content for a write, the replaced and replacing text for an edit.
- **FR-010**: On denial the system MUST make no change, MUST tell the assistant the request was refused, and MUST let the run continue.
- **FR-011**: The decision to allow a change MUST be enforced outside the window that displays the dialog; a window that never shows the dialog MUST NOT result in a change.

**Answers during a run**

- **FR-012**: An approval decision or a question answer for the pending request of the run in progress MUST reach that run while it is in progress, and the run MUST continue within one second of the answer.
- **FR-013**: An answer MUST be accepted only when it names the request that is pending for the run in progress in that conversation and comes from the pane that owns the run. Any other answer MUST be refused with no effect.
- **FR-014**: Delivering the same answer more than once MUST have the effect of delivering it once.
- **FR-015**: Cancelling a run with a pending request MUST close the request as not approved or not answered, MUST make no change, and MUST leave the conversation ready for the next message.
- **FR-016**: Closing the conversation, the pane or the app with a pending request MUST have the same result as FR-015, and the request MUST NOT reappear after a restart.
- **FR-017**: While a backup or restore holds the profile, starting a run MUST still be refused as it is today; this feature MUST NOT open a way to change files during that time.

**What the person sees**

- **FR-018**: A conversation with no bound folder MUST show that file tools are unavailable, that the cause is the missing folder, and the action that binds one. The text MUST exist in every supported language.
- **FR-019**: The transcript MUST show each tool step with its tool, its target and its outcome: completed, refused by the person, refused by scope, or failed.
- **FR-020**: The text "unknown tool" MUST NOT appear for any tool listed in FR-001.

**Boundaries kept**

- **FR-021**: The desktop sidecar MUST continue to import no tool module and no gateway module and MUST execute no tool itself (083 FR-016). It passes configuration; assembly and execution stay in the runtime.
- **FR-022**: The event and checkpoint formats and the order of gateway stages MUST NOT change. The runtime loop and the gateway interface MUST NOT change except for one additive, optional way to leave tools out of what a run is offered (maintainer ruling of 2026-12-04, recorded in ADR 0023 D3 and D8, made when planning showed that FR-002 cannot be met otherwise); a caller that does not use it MUST see no difference.
- **FR-023**: Hosts other than the desktop app MUST behave exactly as before when they do not opt in.
- **FR-024**: Changes to the desktop request protocol MUST be additive: no existing method, field or error changes meaning.
- **FR-025**: The decisions in FR-021 and FR-012 to FR-016 MUST be recorded in an architecture decision record before implementation starts.

### Key Entities

- **Bound workspace folder**: The folder a person attached to a conversation. It is the outer limit of every file tool. It already exists as the conversation's working scope.
- **Tool step**: One use of a tool inside a run, with a tool name, a target and an outcome.
- **Pending request**: An approval or a question that a run is waiting on. It belongs to one run of one conversation, has an identity, and ends by an answer, a cancel, or the end of the run.
- **Answer**: The person's decision or reply for one pending request.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a conversation with a bound folder, a person gets a correct answer about the content of a file in that folder in a single message, with no "unknown tool" text.
- **SC-002**: In 20 of 20 trials, a write or edit that the person denies leaves the file system unchanged.
- **SC-003**: In 20 of 20 trials, a request to read or write outside the bound folder is refused and nothing outside is read or changed.
- **SC-004**: After the person answers an approval or a question, the run continues within one second in 20 of 20 trials.
- **SC-005**: After cancelling a run with an open dialog, the composer accepts and completes the next message within two seconds in 20 of 20 trials.
- **SC-006**: A person who opens a conversation with no bound folder can state, without help, why tools are off and what to do, from the window alone.
- **SC-007**: Ten consecutive runs that each include one approved write complete in one app session with no hang and no disconnect.
- **SC-008**: Every existing automated check for other hosts passes unchanged.

## Assumptions

- The fixes in pull request 12 (follow-up messages, cancel during a run, the request limit) are in place; this feature builds on them.
- The existing approval and question dialogs of the desktop window are reused; this feature does not redesign them beyond the content named in FR-009.
- The explanation for a conversation with no bound folder (FR-018) adds something to the window. The usability statements for it are: the person can tell that tools are off, why, and what to do next. On 2026-12-04 the maintainer picked, from three prototypes, one line directly above the composer that states that file tools are off, that binding a folder turns them on, and offers the bind action; the line is absent when a folder is bound. The picked states are `mockups/no-folder-line-unbound.png` and `mockups/no-folder-line-bound.png`. They are static mocks that fix placement and wording, not pixel-exact targets.
- "Inside the bound folder" follows the existing workspace validation rules of the desktop profile; this feature adds no second definition.
- Limits on file size and on how much of a change a dialog shows use the existing limits of the built-in tools where they exist.
- Existing conversations keep their bound folder or their lack of one; there is nothing to migrate.
- Out of scope: running commands, network tools, a sandbox, tools from external servers, a screen for editing permission rules, any change to the web app, loading earlier messages when switching conversations, and layout changes.
- The wording of the 078 contract for answer methods ("mutates") is not edited by this feature; the architecture decision record states how an answer relates to the lease held by its own run.
