import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { VOCABULARY, VOCABULARY_EN, statusKey } from "../vocabulary";

export type TranslationMessages = Record<string, Record<string, string>>;

export interface Translation {
  t: (key: string) => string;
  locale: string;
  setLocale: (locale: string) => void;
}

const fallbackMessages: TranslationMessages = {
  en: {
    // Consequence wording shared by every host (see ../vocabulary).
    ...VOCABULARY_EN,
    "navigation.label": "Conversations",
    "navigation.close": "Close conversations",
    "inspection.panel": "Inspection panel",
    "inspection.dismiss": "Dismiss inspection panel",
    "inspection.close": "Close inspection panel",
    "inspection.categories": "Inspection categories",
    "inspection.tab.skills": "Skills",
    "inspection.tab.tools": "Tools",
    "inspection.tab.mcp": "MCP",
    "inspection.tab.memory": "Memory",
    "inspection.searchMemory": "search memory",
    "inspection.searchMemoryPlaceholder": "Search memory...",
    "inspection.skills.loading": "Loading skills...",
    "inspection.skills.error": "Unable to load skills.",
    "inspection.skills.empty": "No skills to show.",
    "inspection.tools.loading": "Loading tools...",
    "inspection.tools.error": "Unable to load tools.",
    "inspection.tools.empty": "No tools to show.",
    "inspection.mcp.loading": "Loading MCP servers...",
    "inspection.mcp.error": "Unable to load MCP servers.",
    "inspection.mcp.empty": "No MCP servers to show.",
    "inspection.memory.loading": "Loading memory entries...",
    "inspection.memory.error": "Unable to load memory entries.",
    "inspection.memory.empty": "No memory entries to show.",
    "inspection.approval": "approval",
    "inspection.readOnly": "read-only",
    "empty.title": "Start a conversation",
    "agentControls.title": "Agent controls",
    "agentControls.description": "Authoritative execution posture for this conversation.",
    "agentControls.refresh": "Refresh",
    "agentControls.loading": "Loading agent controls...",
    "agentControls.unavailable": "Agent controls are unavailable.",
    "agentControls.sessionRequired": "Start or open a conversation to view agent controls.",
    "agentControls.notAvailable": "Not available",
    "agentControls.permission.title": "Plan and permission posture",
    "agentControls.permission.default": "Host default",
    "agentControls.permission.hostDefault": "Use host default",
    "agentControls.permission.active": "Active run",
    "agentControls.permission.lastAccepted": "Last accepted run",
    "agentControls.permission.ruleDefault": "Rule default",
    "agentControls.permission.draft": "Draft for next run",
    "agentControls.permission.nextRun": "Permission mode for next run",
    "agentControls.permission.readOnly": "No permission changes are available.",
    "agentControls.permission.planExitApproval": "Leaving plan mode requires the existing approval flow.",
    "agentControls.context.title": "Folder context",
    "agentControls.context.current": "Current context",
    "agentControls.context.unbound": "Not bound",
    "agentControls.context.available": "Available contexts",
    "agentControls.context.noneAvailable": "No bindable contexts are available.",
    "agentControls.cost.title": "Cost and budget",
    "agentControls.cost.session": "Conversation spend",
    "agentControls.cost.monthly": "Monthly spend",
    "agentControls.cost.pricing": "Pricing status",
    "agentControls.cost.tracking": "Tracking status",
    "agentControls.cost.messageGuard": "Message guard",
    "agentControls.cost.sessionGuard": "Conversation guard",
    "agentControls.cost.monthlyGuard": "Monthly guard",
    "agentControls.cost.preTurnGuard": "Pre-turn guard",
    "agentControls.cost.loading": "Loading",
    "agentControls.cost.unavailable": "Unavailable",
    "agentControls.cost.unpriced": "Unpriced",
    "agentControls.cost.notTracked": "Not tracked",
    "agentControls.cost.partial": "partially priced",
    "settings.workspace.sessionRequired": "An active conversation is required.",
  },
};

/** The default map as written, for the test that holds its wording to the shared glossary. */
export const __fallbackMessages = fallbackMessages;

function lookup(messages: TranslationMessages, key: string, locale: string): string {
  // The shared vocabulary is the last layer, not part of the default map: a host
  // that passes its own `messages` replaces the defaults entirely, and without
  // this a component like ApprovalDialog would render "approval.alwaysAllow" to
  // any host that had not copied those keys into its own dictionary.
  //
  // The shared translation for the active locale sits between the host's own
  // locale map and the English fallbacks, so a host that never copied a key
  // still reads its own language rather than English.
  //
  // The package's own default English map is the very last layer for the same
  // reason as the vocabulary: components such as MessageList ("empty.title") and
  // AgentControlsSettings ("agentControls.*") ask for keys that only live there,
  // and a host that supplied its own `messages` rendered them as raw keys.
  return (
    messages[locale]?.[key] ??
    VOCABULARY[locale]?.[key] ??
    messages.en?.[key] ??
    VOCABULARY_EN[key] ??
    fallbackMessages.en?.[key] ??
    key
  );
}

const I18nContext = createContext<Translation>({
  t: (key) => lookup(fallbackMessages, key, "en"),
  locale: "en",
  setLocale: () => undefined,
});

/** True inside any PresentationI18nProvider; lets an `inherit` provider defer to its ancestor. */
const HasProviderContext = createContext(false);

export function PresentationI18nProvider({
  children,
  messages = fallbackMessages,
  defaultLocale = "en",
  storageKey,
  inherit = false,
}: {
  children: ReactNode;
  messages?: TranslationMessages;
  defaultLocale?: string;
  storageKey?: string;
  /** Reuse an ancestor provider's locale state when there is one, so nested wrappers stay in sync. */
  inherit?: boolean;
}) {
  const hasAncestor = useContext(HasProviderContext);
  const [locale, setLocaleState] = useState(() => {
    try {
      const stored = storageKey ? localStorage.getItem(storageKey) : null;
      return stored && messages[stored] ? stored : defaultLocale;
    } catch {
      return defaultLocale;
    }
  });

  const inheriting = inherit && hasAncestor;

  useEffect(() => {
    if (inheriting) return;
    document.documentElement.lang = locale;
  }, [locale, inheriting]);

  const value = useMemo<Translation>(
    () => ({
      locale,
      t: (key) => lookup(messages, key, locale),
      setLocale(next) {
        if (!messages[next]) return;
        setLocaleState(next);
        try {
          if (storageKey) localStorage.setItem(storageKey, next);
        } catch {
          // Storage is optional presentation state.
        }
      },
    }),
    [locale, messages, storageKey],
  );

  if (inheriting) return <>{children}</>;

  return (
    <HasProviderContext.Provider value={true}>
      <I18nContext.Provider value={value}>{children}</I18nContext.Provider>
    </HasProviderContext.Provider>
  );
}

export function useTranslation(): Translation {
  return useContext(I18nContext);
}

/** A projected status enum in the reader's language; an unlisted value is shown as it is. */
export function statusLabel(t: (key: string) => string, value: string): string {
  const key = statusKey(value);
  const label = t(key);
  return label === key ? value : label;
}
