# Quickstart: checking Desktop Workspace Tools Polish

## Before you start

- `npm ci` at the repository root, and `uv sync`.
- A scratch folder named `notes-demo` with two small text files. Note their content.
- On Windows, keep the pytest temporary path short, for example `--basetemp="$TEMP/lp96"`.

## Automated checks

```
npm run typecheck -w @loopplane/desktop
npm test -w @loopplane/desktop
npm test -w @loopplane/web
npm run build -w @loopplane/desktop
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest tests/contract -q
uv run pytest tests/integration/test_desktop_sidecar.py tests/unit/test_desktop_workspace.py -q
```

`npm test -w @loopplane/web` also runs the shared package's components as the web app uses them.

Expected: all pass. The web tests pass with no change to their expected text (SC-008).

## Live checks on the unpackaged app

Run each in English and in Traditional Chinese unless it says otherwise.

1. **Folder name (U1)**: bind `notes-demo`. The sidebar summary, the folder list and the conversation header show `notes-demo`. Bind a second folder with the same name from another place: it shows `notes-demo (2)`.
2. **Outcome words (U3)**: with a scripted model, produce a completed read, a refused write, a read outside the folder, a read of a missing file, and a write cancelled while its dialog is open. The rows read Completed, Refused by you, Refused: outside the folder, Failed, Cancelled (or the Chinese words). Reopen the conversation: the same words.
3. **Reasons**: in Traditional Chinese, open the detail of the refused and failed rows. The reasons are in Chinese and the file names are unchanged.
4. **Remove (U2)**: choose Remove beside `notes-demo`. Within a second it leaves the list, the notice says its files were not changed, and the no-folder line appears. Compare the folder's files with your note: no change. Send a message: one reply, no tool step, no failed attempt.
5. **Remove a folder not in use**: with two folders bound, remove the one not in use. The other stays selected.
6. **Run in progress**: during a run, Remove cannot be chosen.
7. **Folder gone (U4)**: rename the bound folder on disk. Within ten seconds the sidebar shows it as unavailable, with no message sent. Rename it back: ready again. Repeat with the window in the background and bring it to the front: up to date within two seconds.
8. **Dialogs**: trigger a question with three options: one choice only, and the hint says to choose one. In the question dialog and in the approval dialog press Tab twenty times and Shift+Tab twenty times: focus stays in the dialog. Escape and Stop run behave as before.

## Rollback

Every change is in the desktop app or is an unused optional prop of the shared
package. Reverting the feature's commits restores 095 behaviour. Folders bound
during the feature keep their names, which older builds show as plain labels.
