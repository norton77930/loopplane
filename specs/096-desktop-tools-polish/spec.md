# Feature Specification: Desktop Workspace Tools Polish

**Feature Branch**: `096-desktop-tools-polish`
**Created**: 2026-12-05
**Status**: Draft
**Input**: Unit 095 (desktop workspace tools) is Verified, but the owner listed usability gaps that remain in the desktop app. A bound folder is shown by the generic label "Workspace", not its name. Tool step rows read "success", "Denied by you" and "Outside the folder", not the outcome words 095 FR-019 asks for, and a write cancelled while its approval dialog was open reads "failure". Reasons written in English by the runtime appear untranslated in the Traditional Chinese window. The question dialog shows checkboxes for prompts that take one answer, and Tab moves focus out of the approval and question dialogs. After a bound folder disappears from disk, the sidebar keeps saying Ready until a later run fails. No screen can remove a bound folder. After a folder is removed, the next run first fails and then retries without a folder. The owner settled the open choices on 2026-12-05 (see Clarifications).

## Clarifications

### Session 2026-12-05

- Q: Which words do tool step rows use? → A: English "Completed", "Refused by you", "Refused: outside the folder", "Failed", "Cancelled". Traditional Chinese "已完成", "你已拒絕", "已拒絕：超出資料夾範圍", "失敗", "已取消". A write cancelled while its approval dialog was open shows Cancelled, not Failed.
- Q: Where does the control that removes a bound folder go? → A: A "Remove" control beside each folder in the expanded sidebar folder list, on the same row as the existing relink control. The owner picked this from text previews; there is no image mockup.
- Q: How are runtime reasons shown in the Traditional Chinese window? → A: The desktop window translates the reasons it knows. A reason it does not know is shown as written. Runtime strings are not changed, so the web app and the command line are not affected.
- Q: Is the English no-folder line kept? → A: Yes: "File tools are off. Bind a folder so I can read and change the files in it."
- Q: Which usability statements decide acceptance? → A: U1 to U4 under "Usability statements", as drafted.

### Session 2026-12-08

- Q: How does the window check that a bound folder is still there, given that the only existing check, `workspace.revalidate`, is a mutation that takes the profile mutation lease and rewrites the profile on every success? → A: Add one read-only desktop request that reports availability without taking the lease and without writing. FR-024 is reworded to allow this one request. Polling the existing mutation was rejected: it would rewrite the profile every few seconds and could not run during a run.
- Q: The desktop window does not load a past conversation, and `session.history` returns role and text only, so a reopened conversation shows no tool rows. How are the "after reopening" clauses of User Story 1 scenario 7, FR-003, FR-004 and SC-001 accepted? → A: As a known limit of 096. The rule that decides the word from the recorded reason is covered by unit tests; it is not observed in the window. Loading a past conversation with its tool rows is a later unit, because it changes what `session.history` returns. Live acceptance of 096 covers the words as they appear live.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Know what happened in each tool step (Priority: P1)

A person reads the transcript of a run in which the assistant used file tools. Each tool step states its outcome in the person's language with one of five words: completed, refused by the person, refused because the path is outside the folder, failed, or cancelled. When a step was refused or failed, the reason is shown in the person's language as well.

**Why this priority**: Every run with tools shows these rows. Wrong or English outcome words make the person unsure whether a file was changed, which is the main risk a file tool carries.

**Independent Test**: With the window set to Traditional Chinese, run one conversation that produces a completed read, a refused write, a read outside the folder, a failed read of a missing file and a write cancelled while its dialog is open. Check that each row shows the agreed word and a Chinese reason, and that reopening the conversation shows the same words.

**Acceptance Scenarios**:

1. **Given** a step that completed, **When** the row is shown, **Then** it reads "Completed" in English or "已完成" in Traditional Chinese.
2. **Given** a write the person refused in the approval dialog, **When** the row is shown, **Then** it reads "Refused by you" or "你已拒絕".
3. **Given** a step refused because its path resolves outside the bound folder, **When** the row is shown, **Then** it reads "Refused: outside the folder" or "已拒絕：超出資料夾範圍".
4. **Given** a step that failed for another reason, **When** the row is shown, **Then** it reads "Failed" or "失敗" and shows the reason.
5. **Given** a write whose approval dialog was open when the person stopped the run, **When** the row is shown, **Then** it reads "Cancelled" or "已取消", not Failed.
6. **Given** the window in Traditional Chinese and a refusal or failure whose reason the window knows, **When** the row is shown, **Then** the reason appears in Traditional Chinese, and any file name in it is kept as written.
7. **Given** a conversation with these rows, **When** the person reopens it later, **Then** every row shows the same outcome word as it did live.

---

### User Story 2 - Remove a bound folder (Priority: P1)

A person no longer wants LoopPlane to reach a folder. In the expanded folder list in the sidebar they choose Remove beside that folder. The folder leaves the list, the person is told its files were not changed, and if it was the folder in use, the line above the composer says file tools are off. The next message runs without tools and gets a normal reply.

**Why this priority**: Without this control a person cannot take back access they granted, short of deleting the app's data.

**Independent Test**: Bind a folder, note the content of its files, choose Remove beside it, and check that it leaves the list, the no-folder line appears, the files are unchanged, and the next message gets a reply with no tool step and no failed first attempt.

**Acceptance Scenarios**:

1. **Given** the expanded folder list with a bound folder, **When** the person looks at its row, **Then** a Remove control sits on that row, beside the relink control when there is one.
2. **Given** the folder in use, **When** the person chooses Remove, **Then** within one second the folder leaves the list, a notice says the folder was removed from LoopPlane and its files were not changed, and the no-folder line appears above the composer.
3. **Given** a removed folder, **When** the person checks its files, **Then** no file in it was created, changed or deleted.
4. **Given** the folder in use was just removed, **When** the person sends a message, **Then** the run starts without tools on its first attempt and the reply arrives with no failed step and no retry.
5. **Given** several bound folders, **When** the person removes one that is not in use, **Then** the folder in use stays selected and file tools stay on.
6. **Given** several bound folders, **When** the person removes the one in use, **Then** no other folder is selected in its place, and file tools stay off until the person picks one.
7. **Given** a run in progress, **When** the person looks at the folder list, **Then** Remove cannot be chosen until the run ends.

---

### User Story 3 - See which folder is bound (Priority: P2)

A person binds a folder and sees it named by its own name, such as "my-project", wherever the window shows the bound folder: the sidebar summary, the folder list and the header line of the conversation.

**Why this priority**: With two or more folders bound, the generic label makes them impossible to tell apart. With one folder, the person can still work.

**Independent Test**: Bind a folder named "notes-demo" and check that the sidebar summary, the folder list and the conversation header show "notes-demo", in both languages.

**Acceptance Scenarios**:

1. **Given** a newly bound folder, **When** the window shows it, **Then** it carries the folder's own name (the last part of its path) in every place that shows the bound folder.
2. **Given** a folder whose name is the same as a folder already bound, **When** it is bound, **Then** it is shown with a number added, for example "src (2)", so the two can be told apart.
3. **Given** a folder bound before this change, which still carries the generic label, **When** the window shows it, **Then** the label appears in the window's language ("Workspace" or "工作區").
4. **Given** the root of a drive is bound, **When** the window shows it, **Then** it carries the drive's name, for example "D:".

---

### User Story 4 - Notice that a folder is gone (Priority: P2)

A bound folder is moved, renamed or deleted outside LoopPlane while the app is open. The sidebar shows the folder as unavailable without the person sending another message. When the folder returns at the same place, the sidebar shows it as ready again.

**Why this priority**: A person who trusts a stale Ready sends a message, waits for a run, and only then learns the folder is gone.

**Independent Test**: Bind a folder, rename it on disk while the app is open, and check that the sidebar shows it as unavailable within ten seconds without a message being sent. Rename it back and check that it shows as ready again.

**Acceptance Scenarios**:

1. **Given** a bound folder that disappears from disk while the window is open, **When** ten seconds pass, **Then** the sidebar shows it as unavailable without any message being sent.
2. **Given** a bound folder that disappeared while the window was in the background, **When** the window comes back to the front, **Then** the sidebar shows it as unavailable within two seconds.
3. **Given** a folder shown as unavailable, **When** it returns at the same path, **Then** the sidebar shows it as ready again within the same times.
4. **Given** the folder in use is unavailable, **When** the person looks above the composer, **Then** the window says the folder cannot be used, as 095 FR-006 already requires.

---

### User Story 5 - Answer dialogs with the keyboard and the right controls (Priority: P3)

The assistant asks a question that takes one answer, or asks to write a file. The dialog shows one-choice controls for the question, and keyboard focus stays inside the dialog while the person moves through it with Tab and Shift+Tab.

**Why this priority**: Both dialogs already work with a mouse. This removes a misleading control and a keyboard trap that sends focus behind the dialog.

**Independent Test**: Trigger a question with three options and check that only one can be chosen. Press Tab and Shift+Tab twenty times each in the question dialog and in the approval dialog, and check that focus never leaves the open dialog.

**Acceptance Scenarios**:

1. **Given** a question from the assistant, **When** the dialog opens, **Then** its options are one-choice controls, choosing one clears any earlier choice, and the hint says to choose one.
2. **Given** an open question or approval dialog, **When** the person presses Tab on its last control, **Then** focus moves to its first control, and Shift+Tab on its first control moves focus to its last.
3. **Given** an open dialog, **When** the person presses Escape or uses Stop run, **Then** the dialog behaves as it does today.

---

### Edge Cases

- A step that was still running when the person cancelled the run, with no dialog open, reads Cancelled live. If no result was recorded for it, reopening the conversation repairs it and the row then reads Failed with the translated repair reason, because the record no longer says it was cancelled.
- A step that was cut off and repaired when the conversation was reopened reads Failed, and its reason is translated.
- A reason the window does not know is shown as written, under the agreed outcome word.
- A reason that carries a file path or file name keeps the path or name unchanged, in both languages.
- The person removes a folder while its availability is being checked: the folder leaves the list and nothing shows it again.
- The person removes the last bound folder: the list shows its empty text and the bind control stays available.
- Removing a folder that another conversation also used: that conversation runs without tools until the person selects a folder.
- A folder whose name is very long: the window shortens it on screen, and the full name is available on hover or focus.
- Several folders disappear at once: each is shown as unavailable within the same times.
- A question with only one option still uses a one-choice control.

## Requirements *(mandatory)*

### Functional Requirements

**Tool step outcomes and reasons**

- **FR-001**: Every tool step row MUST show exactly one of five outcomes, worded as in Clarifications for the window's language: completed, refused by the person, refused because outside the folder, failed, cancelled.
- **FR-002**: A step whose approval was pending when the person stopped the run, or that had not finished when the run was cancelled, MUST show Cancelled.
- **FR-003**: A step the person refused in the approval dialog MUST show Refused by you, both live and when the conversation is reopened.
- **FR-004**: For every step whose result was recorded, the outcome shown MUST be the same live and after the conversation is reopened.
- **FR-005**: In Traditional Chinese, the window MUST show in Traditional Chinese every refusal or failure reason it knows, at least: outside the bound folder, no folder bound, refused by the person, cancelled while waiting for the person, tool not available, file not found, file is not text, file changed since it was read, time limit exceeded, cut off and repaired on reopening, no person available to answer, question not answered.
- **FR-006**: A translated reason MUST keep any file path or name it carries unchanged. A reason the window does not know MUST be shown as written.
- **FR-007**: The words and reasons the runtime sends MUST NOT change. The web app and the command line MUST show what they show today.

**Removing a bound folder**

- **FR-008**: The expanded sidebar folder list MUST offer a Remove control on every folder row, on the same row as the relink control when that is shown.
- **FR-009**: Remove MUST take the folder out of LoopPlane only. It MUST NOT create, change, move or delete any file or folder on disk.
- **FR-010**: After Remove, the window MUST say that the folder was removed from LoopPlane and its files were not changed.
- **FR-011**: When the removed folder was the one in use, the window MUST show the no-folder line at once and MUST NOT select another folder in its place.
- **FR-012**: The next run after the folder in use was removed MUST start without a folder and without tools on its first attempt.
- **FR-013**: Remove MUST NOT be available while a run is in progress.

**Folder names**

- **FR-014**: A newly bound folder MUST be named by the last part of its path; a drive root MUST be named by the drive.
- **FR-015**: When that name is already used by a bound folder, a number MUST be added so that every bound folder has a distinct name.
- **FR-016**: Folders bound before this change MUST keep their stored name. The old generic name MUST be shown in the window's language.
- **FR-017**: The bound folder's name MUST appear in the sidebar summary, the folder list and the conversation header line.

**Availability**

- **FR-018**: While the app is open, a bound folder that disappears or becomes unreadable MUST be shown as unavailable within ten seconds, without the person sending a message.
- **FR-019**: When the window comes back to the front, the availability of bound folders MUST be brought up to date within two seconds.
- **FR-020**: A folder that becomes usable again at the same path MUST be shown as ready again within the same times.

**Dialogs**

- **FR-021**: A question from the assistant MUST be answered with one-choice controls, and its hint MUST say to choose one.
- **FR-022**: While an approval or question dialog is open, Tab and Shift+Tab MUST move focus only among that dialog's controls, wrapping at either end.

**Wording kept**

- **FR-023**: The English no-folder line MUST stay "File tools are off. Bind a folder so I can read and change the files in it." The Traditional Chinese line stays as it is.

**Limits**

- **FR-024**: This feature MUST NOT change the event format, checkpoint fields, existing desktop request methods or how runtime and gateway word their reasons. It reuses the existing desktop requests to bind, remove and list folders. It MAY add exactly one desktop request: a read-only availability check that takes no lease, writes nothing and returns no path. The 078 request contract gains one additive row for it and is otherwise unchanged (owner's ruling, 2026-12-08).
- **FR-025**: This feature MUST NOT add a dependency, and MUST NOT change behavior outside the desktop app.

### Usability statements

Each statement is named in the check of at least one acceptance gate.

- **U1**: The person can tell which folder is bound by its name.
- **U2**: The person can remove a folder and see right away that file tools are off and that the files themselves were not touched.
- **U3**: Every tool step states its outcome in the person's language: completed, refused by them, refused because outside the folder, failed, or cancelled.
- **U4**: After a folder disappears from disk, the sidebar shows it as unavailable without the person sending another message.

### Key Entities

- **Folder reference**: a bound folder as the window sees it: its name, its availability (ready, unavailable, needs relinking) and the actions offered on it. Its name now comes from the folder; its path stays private to the desktop app.
- **Tool step outcome**: the agreed outcome of one tool step (completed, refused by the person, refused because outside the folder, failed, cancelled) plus its reason, which may be translated for display.
- **Known reason**: a reason sent by the runtime that the window can recognize and translate, possibly carrying a file path or name that must be kept.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a scripted run covering all five outcomes, done in each language, 100% of tool step rows show the agreed outcome word, both live and after reopening the conversation.
- **SC-002**: In Traditional Chinese, every reason listed in FR-005 is shown in Traditional Chinese; zero English sentences appear in those rows apart from file names and paths.
- **SC-003**: A person can remove the folder in use in one action from the expanded list, and within one second the no-folder line is shown. A file-by-file comparison of the folder before and after shows no change.
- **SC-004**: In 10 of 10 trials, the first message after removing the folder in use gets a reply without a failed attempt or a retry.
- **SC-005**: Each bound folder is shown by its own name in all three places, and two bound folders never share a name.
- **SC-006**: A folder renamed on disk while the app is open is shown as unavailable within ten seconds in 10 of 10 trials, with no message sent.
- **SC-007**: In both dialogs, forty Tab and Shift+Tab presses never move focus out of the dialog, and a question never allows more than one answer.
- **SC-008**: The web app and command-line checks pass with no change to their expected output.

## Assumptions

- The person is the only user of the desktop app on that computer, as in 095.
- The window does not receive folder paths today, and this feature keeps it that way: a name is enough to tell folders apart, and a number is added when two names collide.
- The folder name is stored with the folder reference, like the generic label is today. The folder reference is already part of what a backup carries.
- Removing a folder needs no confirmation dialog. It changes no file, and the folder can be bound again at once. The notice after removal makes that clear.
- The selected folder is shared by all conversations in the window, as today. Removing it clears the selection for all of them.
- When the app starts with no folder selected, it keeps picking the first ready folder as today. FR-011 applies only right after a removal.
- Every question from the assistant takes one answer: the runtime's question has a text and options, with no way to ask for several answers. Questions with several answers are not part of this feature.
- The owner picked the Remove placement from text previews, not an image mockup. Acceptance therefore uses live checks against this spec for the new and changed states, not screenshot comparison with a mockup.
- The ten-second and two-second times assume a local disk. A network folder that answers slowly may take longer to be shown as unavailable.
- Not in scope:
  - capturing the packaged build;
  - the web app;
  - the 095 notes on queued submits, overlap with shutdown teardown, killed processes and the MCP flush.
