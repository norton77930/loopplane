/**
 * How the window shows a bound folder's stored label (spec 096 FR-016, FR-017).
 *
 * The label is whatever the sidecar stored. A folder bound before 096 carries
 * the generic label `Workspace`, which is shown in the window's language; every
 * other label is shown as stored. A long name is shortened on screen, while its
 * whole text stays available as the hover title and to assistive technology.
 */

import type { CSSProperties } from "react";

import { useTranslation } from "./i18n";

/** The label the sidecar stores when the caller gives none. */
export const GENERIC_WORKSPACE_LABEL = "Workspace";

/** Longest name shown in full; a longer one keeps this many characters, then "…". */
export const WORKSPACE_NAME_LIMIT = 32;

type Translate = (key: string) => string;

export type WorkspaceDisplayName = {
  /** The whole name in the window's language: the Remove name, the notice, titles. */
  full: string;
  /** What fits on screen: `full`, or its first characters and an ellipsis. */
  short: string;
};

export function workspaceDisplayName(
  label: string,
  t: Translate,
): WorkspaceDisplayName {
  const full =
    label === GENERIC_WORKSPACE_LABEL ? t("workspace.genericLabel") : label;
  const characters = Array.from(full);
  const short =
    characters.length > WORKSPACE_NAME_LIMIT
      ? `${characters.slice(0, WORKSPACE_NAME_LIMIT - 1).join("")}…`
      : full;
  return { full, short };
}

/** Visually hidden but read aloud, so no stylesheet entry is needed. */
const READ_ALOUD_ONLY: CSSProperties = {
  position: "absolute",
  width: 1,
  height: 1,
  margin: -1,
  padding: 0,
  overflow: "hidden",
  clip: "rect(0 0 0 0)",
  whiteSpace: "nowrap",
  border: 0,
};

/** A folder's name for display: plain text, or shortened with the whole name kept. */
export function WorkspaceName({ label }: { label: string }) {
  const { t } = useTranslation();
  const { full, short } = workspaceDisplayName(label, t);
  if (short === full) return <>{full}</>;
  return (
    <span title={full}>
      <span aria-hidden="true">{short}</span>
      <span style={READ_ALOUD_ONLY}>{full}</span>
    </span>
  );
}
