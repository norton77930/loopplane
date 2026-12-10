import type { ReactElement } from "react";

import type { RunState } from "../runState";

const PATHS: Record<RunState, ReactElement> = {
  idle: <circle cx="10" cy="10" r="5.5" />,
  streaming: (
    <>
      <circle cx="5" cy="10" r="1.4" fill="currentColor" />
      <circle cx="10" cy="10" r="1.4" fill="currentColor" />
      <circle cx="15" cy="10" r="1.4" fill="currentColor" />
    </>
  ),
  tool: <path d="M10 3.5a6.5 6.5 0 106.5 6.5" />,
  approval: <path d="M10 5v6.5M10 14.6h.01" />,
  completed: <path d="M4.5 10.5l3.5 3.5 7.5-8" />,
  stopped: <rect x="5.5" y="5.5" width="9" height="9" rx="1" fill="currentColor" />,
  failed: <path d="M5.5 5.5l9 9M14.5 5.5l-9 9" />,
  limited: <path d="M15.5 4v12M3.5 10h8M8 6l4 4-4 4" />,
};

/** The state's shape on its own, for a line of text that already has its colour. */
export function StateGlyph({ state, size = 12 }: { state: RunState; size?: number }) {
  return (
    <svg
      className={state === "tool" ? "spin" : undefined}
      width={size}
      height={size}
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      focusable="false"
      aria-hidden="true"
    >
      {PATHS[state]}
    </svg>
  );
}

/**
 * The state's icon in its colour pair. Decorative: the state's word sits beside it
 * wherever it is drawn, so the mark is hidden from assistive technology.
 */
export function StateMark({ state, size = "md" }: { state: RunState; size?: "sm" | "md" }) {
  return (
    <span className={`state-mark state-${state}${size === "sm" ? " sm" : ""}`} data-state={state} aria-hidden="true">
      <StateGlyph state={state} size={size === "sm" ? 12 : 16} />
    </span>
  );
}
