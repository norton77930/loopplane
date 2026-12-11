/**
 * The inspection section at the foot of the activity column (issue #71).
 *
 * Folded, it is one line: the model, the cost and a small bar with the share of the context in
 * use. Opened, it lists the items that are available and folds the unavailable ones into a
 * single line, with their count, that opens in its own right. The host words every label and
 * value (see `inspectionFootItems`); this component only arranges them.
 */

import { useId, useState, type ReactNode } from "react";

import { useTranslation } from "../i18n/i18n";

/** One fact about the conversation. A `null` value says the host cannot tell it. */
export type InspectionFootItem = { id: string; label: string; value: string | null };

export interface InspectionFootProps {
  model?: string | null;
  /** The cost figure for the folded line. */
  cost?: string | null;
  /** The share of the context in use, 0 to 100. Absent when the host cannot say. */
  contextPercent?: number | null;
  items?: InspectionFootItem[];
  /** A line the host wants read while the section is folded, such as why a request was refused. */
  note?: string | null;
  /** Whether the section starts opened. */
  defaultOpen?: boolean;
  /** Follows an opening or closing, for a host that keeps its own switch. */
  onOpenChange?: (open: boolean) => void;
  /** Controlled: the host owns whether the section is open. */
  open?: boolean;
  /** Further content under the items, inside the opened section. */
  children?: ReactNode;
}

/** From here the bar warns that the conversation is close to its limit. */
const HOT_PERCENT = 90;

function Chevron({ size }: { size: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m4 6 4 4 4-4" />
    </svg>
  );
}

export function InspectionFoot({
  model,
  cost,
  contextPercent,
  items = [],
  note,
  defaultOpen = false,
  open: controlledOpen,
  onOpenChange,
  children,
}: InspectionFootProps) {
  const { t } = useTranslation();
  const [ownOpen, setOwnOpen] = useState(defaultOpen);
  const [showUnavailable, setShowUnavailable] = useState(false);
  const bodyId = useId();
  const unavailableId = useId();
  const open = controlledOpen ?? ownOpen;
  const available = items.filter((item) => item.value !== null);
  const unavailable = items.filter((item) => item.value === null);
  const percent = typeof contextPercent === "number" ? Math.max(0, Math.min(100, Math.round(contextPercent))) : null;
  const hasSummary = Boolean(model) || Boolean(cost) || percent !== null;
  const unavailableLine = t(unavailable.length === 1 ? "inspectionFoot.unavailable.one" : "inspectionFoot.unavailable.other").replace(
    "{n}",
    String(unavailable.length),
  );

  function toggle() {
    const next = !open;
    setOwnOpen(next);
    onOpenChange?.(next);
  }

  return (
    <section className="inspection-foot" aria-label={t("inspection.heading")} data-open={open}>
      {/* The whole head opens and closes the section; the button is its keyboard and screen-reader
          handle, so its name stays the section's name and the summary is read as plain text. */}
      <div className="inspection-foot-head" onClick={toggle}>
        <button type="button" className="inspection-foot-title" aria-expanded={open} aria-controls={bodyId}>
          <span>{t("inspection.heading")}</span>
          <span className="inspection-foot-chevron" aria-hidden="true">
            <Chevron size={16} />
          </span>
        </button>
        {hasSummary ? (
          <div className="inspection-foot-summary">
            {model ? <span className="inspection-foot-model">{model}</span> : null}
            {cost ? <b className="inspection-foot-cost">{cost}</b> : null}
            {percent !== null ? (
              <span className="inspection-foot-context">
                <span
                  className="inspection-foot-bar"
                  role="progressbar"
                  aria-label={t("inspectionFoot.context")}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={percent}
                  data-hot={percent >= HOT_PERCENT ? "true" : undefined}
                >
                  <i style={{ width: `${percent}%` }} />
                </span>
                <span>{percent}%</span>
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
      {note ? (
        <p className="inspection-foot-note" role="status">
          {note}
        </p>
      ) : null}
      {open ? (
        <div id={bodyId} className="inspection-foot-body">
          {available.length > 0 ? (
            <dl className="inspection-foot-items">
              {available.map((item) => (
                <div key={item.id}>
                  <dt>{item.label}</dt>
                  <dd>{item.value}</dd>
                </div>
              ))}
            </dl>
          ) : null}
          {unavailable.length > 0 ? (
            <div className="inspection-foot-unavailable" data-open={showUnavailable}>
              <button type="button" aria-expanded={showUnavailable} aria-controls={unavailableId} onClick={() => setShowUnavailable((value) => !value)}>
                <span>{unavailableLine}</span>
                <span className="inspection-foot-chevron" aria-hidden="true">
                  <Chevron size={14} />
                </span>
              </button>
              {showUnavailable ? (
                <ul id={unavailableId} aria-label={unavailableLine}>
                  {unavailable.map((item) => (
                    <li key={item.id}>{item.label}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
          {children}
        </div>
      ) : null}
    </section>
  );
}
