import { useEffect, useRef } from "react";

import type { WorkspacePresence } from "./sidecar";

/** How often the window asks which bound folders are still there (096 FR-018). */
export const PROBE_INTERVAL_MS = 8_000;
/** How long one probe may stay unanswered before the next tick may start another. */
export const PROBE_TIMEOUT_MS = 5_000;
/** Probes asked and not yet answered or failed; a tick at this count is skipped. */
export const PROBE_MAX_OUTSTANDING = 2;

type ProbeOptions = {
  /** Absent for a transport that cannot probe: nothing is scheduled. */
  probe: (() => Promise<WorkspacePresence[]>) | undefined;
  /** False while no folder is bound. */
  enabled: boolean;
  /** Called with the newest reply only; never with a failed or older one. */
  onReply: (entries: WorkspacePresence[]) => void;
};

/**
 * Ask `workspace.probe` every eight seconds while the document is visible, and
 * once when it becomes visible or the window regains focus.
 *
 * A probe can queue behind a whole run or a backup, so one never blocks the
 * schedule for good: after `PROBE_TIMEOUT_MS` the next tick may start another,
 * and at most `PROBE_MAX_OUTSTANDING` stay unanswered. A reply older than one
 * already applied is dropped. A failed probe changes nothing.
 */
export function useWorkspaceProbe({ probe, enabled, onReply }: ProbeOptions): void {
  const onReplyRef = useRef(onReply);
  useEffect(() => {
    onReplyRef.current = onReply;
  }, [onReply]);

  useEffect(() => {
    if (!enabled || !probe) return;
    let active = true;
    let sequence = 0;
    let applied = 0;
    let outstanding = 0;
    /** Probes still inside their timeout. */
    let waiting = 0;
    let interval: ReturnType<typeof setInterval> | undefined;
    const timers = new Set<ReturnType<typeof setTimeout>>();

    const visible = () => document.visibilityState !== "hidden";

    function ask() {
      if (!active || !visible()) return;
      if (waiting > 0 || outstanding >= PROBE_MAX_OUTSTANDING) return;
      const mine = ++sequence;
      outstanding += 1;
      waiting += 1;
      let timedOut = false;
      const timer = setTimeout(() => {
        timers.delete(timer);
        timedOut = true;
        waiting -= 1;
      }, PROBE_TIMEOUT_MS);
      timers.add(timer);
      const settle = () => {
        outstanding -= 1;
        if (!timedOut) {
          clearTimeout(timer);
          timers.delete(timer);
          waiting -= 1;
        }
      };
      let asked: Promise<WorkspacePresence[]>;
      try {
        asked = probe!();
      } catch {
        settle();
        return;
      }
      asked.then(
        (entries) => {
          settle();
          if (!active || mine < applied || !Array.isArray(entries)) return;
          applied = mine;
          onReplyRef.current(entries);
        },
        () => settle(),
      );
    }

    function startInterval() {
      if (interval === undefined) interval = setInterval(ask, PROBE_INTERVAL_MS);
    }
    function stopInterval() {
      if (interval !== undefined) clearInterval(interval);
      interval = undefined;
    }
    function onVisibility() {
      if (visible()) {
        ask();
        startInterval();
      } else {
        stopInterval();
      }
    }

    if (visible()) startInterval();
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("focus", ask);
    return () => {
      active = false;
      stopInterval();
      timers.forEach((timer) => clearTimeout(timer));
      timers.clear();
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("focus", ask);
    };
  }, [probe, enabled]);
}
