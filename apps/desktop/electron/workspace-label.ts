/**
 * Folder label from a chosen path (096 FR-014 / FR-015).
 *
 * Pure string logic on purpose: both separator styles are handled whatever
 * platform runs it. The label is never a path: it holds no separator, except
 * the POSIX root, which is `/` itself.
 */

const GENERIC_LABEL = "Workspace";

/** The last part of `path`, a drive root as `D:`, the POSIX root as `/`. */
function lastPart(path: string): string {
  const trimmed = path.replace(/[\\/]+$/, "");
  if (trimmed === "") return path === "" ? GENERIC_LABEL : "/";
  if (/^[A-Za-z]:$/.test(trimmed)) return trimmed;
  const cut = Math.max(trimmed.lastIndexOf("\\"), trimmed.lastIndexOf("/"));
  return trimmed.slice(cut + 1);
}

/**
 * Label for a newly bound folder: the last part of the path, with ` (2)`,
 * ` (3)`, ... added until no label in use equals it.
 */
export function workspaceLabel(
  path: string,
  labelsInUse: readonly string[],
): string {
  const base = lastPart(path);
  const used = new Set(labelsInUse);
  if (!used.has(base)) return base;
  for (let n = 2; ; n += 1) {
    const candidate = `${base} (${n})`;
    if (!used.has(candidate)) return candidate;
  }
}
