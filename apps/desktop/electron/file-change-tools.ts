/**
 * The workspace tools that change a file, each of which asks first (095, ADR 0023 D5). Main and
 * the window both read this list, so it imports nothing.
 */
export const FILE_CHANGE_TOOLS: ReadonlySet<string> = new Set(["write_file", "edit_file"]);
