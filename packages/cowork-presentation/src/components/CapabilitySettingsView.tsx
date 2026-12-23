import { useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { statusLabel, useTranslation } from "../i18n/i18n";
import type { PresentationCapability } from "../models";

export interface CapabilitySettingsTab { id: string; label: string; }
export interface CapabilitySettingsViewProps {
  title: string;
  categoriesLabel: string;
  backLabel: string;
  tabs: CapabilitySettingsTab[];
  initialTabId?: string;
  status?: ReactNode;
  /** Host-projected settings availability; absent means the adapter has no projection. */
  capabilities?: PresentationCapability[] | null;
  /** Shown while `capabilities` is null because the host still waits for it; left out, the line says unavailable. */
  capabilitiesPendingText?: string;
  onCapabilityAction?: (capabilityId: string, action: string) => void | Promise<void>;
  /** The one section the availability list belongs to; left out, it shows above every section. */
  capabilitiesTabId?: string;
  onBack?: () => void;
  renderTab: (id: string) => ReactNode;
}

/** Generic settings workspace. Host adapters supply data/actions and rendered tab content. */
export function CapabilitySettingsView({ title, categoriesLabel, backLabel, tabs, initialTabId, status, capabilities, capabilitiesPendingText, onCapabilityAction, capabilitiesTabId, onBack, renderTab }: CapabilitySettingsViewProps) {
  const { t } = useTranslation();
  const [activeId, setActiveId] = useState(initialTabId ?? tabs[0]?.id ?? "");
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const active = tabs.find((tab) => tab.id === activeId) ?? tabs[0];
  function selectAndFocus(index: number) { const tab = tabs[index]; if (!tab) return; setActiveId(tab.id); tabRefs.current[index]?.focus(); }
  function onTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let nextIndex: number | undefined;
    if (event.key === "ArrowDown") nextIndex = (index + 1) % tabs.length;
    if (event.key === "ArrowUp") nextIndex = (index - 1 + tabs.length) % tabs.length;
    if (event.key === "Home") nextIndex = 0;
    if (event.key === "End") nextIndex = tabs.length - 1;
    if (nextIndex === undefined) return;
    event.preventDefault(); selectAndFocus(nextIndex);
  }
  if (!active) return null;
  const showCapabilities = capabilitiesTabId === undefined || capabilitiesTabId === active.id;
  return (
    <main className="capability-settings">
      <div className="capability-settings-side">
        <header className="capability-settings-header">
          {onBack ? (
            <button type="button" className="settings-back" onClick={onBack}>
              <span aria-hidden="true">←</span>
              <span>{backLabel}</span>
            </button>
          ) : null}
          <div className="settings-title-group">
            <h1>{title}</h1>
            {status}
          </div>
        </header>
        <div className="capability-settings-tabs" role="tablist" aria-label={categoriesLabel} aria-orientation="vertical">
          {tabs.map((tab, index) => (
            <button
              key={tab.id}
              ref={(node) => { tabRefs.current[index] = node; }}
              id={`settings-tab-${tab.id}`}
              type="button"
              role="tab"
              aria-selected={activeId === tab.id}
              aria-controls={`settings-panel-${tab.id}`}
              tabIndex={activeId === tab.id ? 0 : -1}
              className={activeId === tab.id ? "active" : ""}
              onClick={() => setActiveId(tab.id)}
              onKeyDown={(event) => onTabKeyDown(event, index)}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>
      <div className="capability-settings-content">
        {!showCapabilities ? null : capabilities === null ? (
          <p className="settings-state" role="status">{capabilitiesPendingText ?? t("capabilities.unavailable")}</p>
        ) : Array.isArray(capabilities) ? (
          <dl className="capability-settings-status" aria-label={t("capabilities.label")}>
            {capabilities.map((capability) => (
              <div key={capability.id}>
                <dt>{capability.label}</dt>
                <dd>
                  {capability.available
                    ? capability.status === "private_config"
                      ? statusLabel(t, "unavailable")
                      : statusLabel(t, capability.status ?? "available")
                    : statusLabel(t, "unavailable")}
                  {capability.available && onCapabilityAction
                    ? capability.actions.map((action) => (
                        <button key={action} type="button" onClick={() => void onCapabilityAction(capability.id, action)}>{action}</button>
                      ))
                    : null}
                </dd>
              </div>
            ))}
          </dl>
        ) : null}
        <div id={`settings-panel-${active.id}`} className="capability-settings-body" role="tabpanel" aria-labelledby={`settings-tab-${active.id}`}>
          {renderTab(active.id)}
        </div>
      </div>
    </main>
  );
}
