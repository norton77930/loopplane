# Quickstart: Validating Desktop Workspace Tools and In-Run Answers

Details of the contract are in [contracts/workspace-tools.md](contracts/workspace-tools.md)
and of the states in [data-model.md](data-model.md).

## Prerequisites

- `uv sync`, `npm ci`, and `npm run build` in `apps/desktop`.
- A scratch folder with one text file, used as the bound workspace.

## Automated checks

```sh
uv run pytest tests/unit/test_workspace_tools_config.py tests/unit/test_workspace_bound_run.py tests/contract/test_tool_gateway.py tests/contract/test_import_matrix.py tests/contract/test_desktop_boundary.py tests/contract/test_tools_boundary.py -q
uv run pytest tests/integration/test_desktop_sidecar.py tests/unit/test_desktop_interaction_methods.py tests/unit/test_desktop_backup.py -q
npm --prefix apps/desktop run test -- --exclude '.build/**'
```

Run the whole `tests/contract` suite from PowerShell, not from a shell with a
changed `PATH`.

Expected: all pass. The boundary tests pass with one change only, the
function-scoped `loopplane.tools.internal` entry for `host` in the import matrix.

## Live scenarios (unpackaged app, real sidecar, scripted model)

Each scenario starts the app with an empty profile.

1. **No folder.** Open a conversation without binding a folder. Expect the line above the composer and no tool step after asking to read a file.
2. **Read.** Bind the scratch folder and ask what the text file says. Expect a completed read step and the file's content in the reply, with no dialog.
3. **Outside the folder.** Have the model request a path above the folder. Expect a refused step with a reason and a normal end of the run.
4. **Approve a write.** Have the model write a new file. Expect a dialog naming the tool, the relative path and the content; the file does not exist until approval; after approval it exists and the run ends normally.
5. **Deny a write.** Same request, deny. Expect no file, a refused step and a normal end.
6. **Second write asks again.** Two writes in one run; approve the first. Expect a second dialog.
7. **Question.** Have the model ask a question with two options; answer. Expect the dialog to close within one second and the reply to use the answer.
8. **Cancel with a dialog open.** Trigger a write, cancel. Expect no file, status cancelled within two seconds, and a reply to the next message.
9. **Ten writes.** Ten runs with one approved write each in one launch. Expect ten completed runs.
10. **Unbind after a tool, real provider.** With a real model provider configured, bind a folder, have the assistant read a file, unbind, and send a plain message. Expect a normal reply, not an error.

Scenarios 1, 4 and 7 are captured in English with the light theme and in
Traditional Chinese with the dark theme.

## Rollback

Remove `workspace_tools` from the sidecar's runtime config. The desktop then
registers no tool, as before this feature; the runtime additions stay unused.
