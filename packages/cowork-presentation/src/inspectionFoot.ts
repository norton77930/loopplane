/**
 * What the inspection section lists, worded in the reader's language.
 *
 * A host passes what it knows; every value that reaches the screen is a word or a figure meant
 * for a reader, never an id, an enum name or a raw status. What the host cannot tell comes back
 * with a `null` value, which the section folds into its one line of unavailable items.
 */

import type { InspectionFootItem } from "./components/InspectionFoot";
import { inspectionStatusKey } from "./inspection-status";
import type { PresentationAgentControls, PresentationCapability, PresentationInspection } from "./models";
import { permissionPostureLabel } from "./vocabulary";

export type InspectionFootCost = { status: string; usd: string | null };

export interface InspectionFootInput {
  t: (key: string) => string;
  model?: string | null;
  /** What this conversation has cost. */
  cost?: InspectionFootCost | null;
  /** The conversation was opened again, and its cost counts from then. */
  costSinceReopened?: boolean;
  /** What this month has cost so far. */
  monthly?: InspectionFootCost | null;
  /** The share of the context in use, 0 to 100, when the host knows it. */
  contextPercent?: number | null;
  folder?: string | null;
  inspection?: PresentationInspection | null;
  agentControls?: PresentationAgentControls | null;
  /** File changes go through without asking, as the runtime said (ADR 0031). */
  fileChangesGranted?: boolean;
  capabilities?: PresentationCapability[] | null;
}

/** A status that says the thing exists, in words; anything else is "unavailable". */
function availableWord(status: string | undefined, t: (key: string) => string): string | null {
  return status === "available" || status === "read_only" ? t(inspectionStatusKey(status)) : null;
}

/** The cost as a figure, with the caveat when it is partial; null when there is none to show. */
function costWords(part: InspectionFootCost | null | undefined, t: (key: string) => string): string | null {
  if (!part) return null;
  const money = part.usd === null ? null : t("inspectionFoot.money").split("{amount}").join(part.usd);
  if (part.status === "unpriced") return t(inspectionStatusKey("unpriced"));
  if (money === null) return null;
  if (part.status === "partially_unpriced") return `${money} · ${t(inspectionStatusKey("partially_unpriced"))}`;
  return part.status === "priced" || part.status === "available" ? money : null;
}

export function inspectionFootItems(input: InspectionFootInput): InspectionFootItem[] {
  const { t, inspection, agentControls, capabilities } = input;
  const posture = permissionPostureLabel(agentControls, { fileChangesGranted: input.fileChangesGranted });
  // An unrecognised mode comes back as its own id, which is not for a reader.
  const approval = posture !== null && posture.startsWith("posture.") ? t(posture) : null;
  const tools = inspection && !inspection.unavailable ? inspection.tools.filter((tool) => tool.available).length : 0;
  const schedules = capabilities?.find((capability) => capability.id === "schedules");
  const context = typeof input.contextPercent === "number" ? `${Math.round(input.contextPercent)}%` : null;
  const words: Record<string, string> = { approval: "approvalMode", cost: input.costSinceReopened ? "costSinceReopened" : "cost" };
  const item = (id: string, value: string | null): InspectionFootItem => ({ id, label: t(`inspectionFoot.${words[id] ?? id}`), value });

  return [
    item("model", input.model || null),
    item("cost", costWords(input.cost, t)),
    item("context", context),
    item("approval", approval),
    item("folder", input.folder || null),
    item("tools", tools > 0 ? t("inspectionFoot.toolsAvailable").replace("{n}", String(tools)) : null),
    item("uploads", availableWord(inspection?.uploads?.status, t)),
    item("artifacts", availableWord(inspection?.artifacts?.status, t)),
    item("schedules", schedules?.available ? availableWord(schedules.status, t) : null),
    item("monthly", costWords(input.monthly, t)),
  ];
}
