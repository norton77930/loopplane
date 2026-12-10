import { useCallback, useEffect, useState } from "react";

import { useMediaQuery } from "./useMediaQuery";

/**
 * Below this width the three columns (rail, conversation, activity) no longer fit with the
 * conversation panel beside them: the activity column folds into a toggle and the panel
 * opens over the conversation instead of pushing it. Keep in step with the `max-width`
 * in the shell's stylesheet.
 */
export const FOLD_QUERY = "(max-width: 899px)";

/**
 * Whether the conversation panel is open. It starts open where it fits beside the
 * conversation and closed where it would open over it, and follows the width when
 * that changes.
 */
export function useConversationPanel(): {
  open: boolean;
  /** The panel opens over the conversation (a narrow window) rather than beside it. */
  overlay: boolean;
  setOpen: (open: boolean) => void;
  toggle: () => void;
  /** Close the panel after a choice when it is an overlay; a docked panel stays. */
  dismissIfOverlay: () => void;
} {
  const overlay = useMediaQuery(FOLD_QUERY);
  const [open, setOpen] = useState(!overlay);

  useEffect(() => {
    setOpen(!overlay);
  }, [overlay]);

  const toggle = useCallback(() => setOpen((current) => !current), []);
  const dismissIfOverlay = useCallback(() => {
    if (overlay) setOpen(false);
  }, [overlay]);

  return { open, overlay, setOpen, toggle, dismissIfOverlay };
}
