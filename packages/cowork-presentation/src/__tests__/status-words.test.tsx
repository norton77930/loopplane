import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AgentControlsSettings } from "../components/settings/AgentControlsSettings";
import { ModelDefaultSettings } from "../components/settings/ModelDefaultSettings";
import { PresentationI18nProvider, statusLabel } from "../i18n/i18n";

const projection = {
  session_id: "s1",
  permission: {
    default_mode: null,
    selectable_modes: [],
    selection_scope: "run" as const,
    rules_configured: false,
    rule_default: "ask" as const,
    rule_decisions: ["deny", "ask", "allow"] as Array<"deny" | "ask" | "allow">,
    plan_entry_available: false,
    plan_exit_requires_approval: false,
    active_run: null,
    last_accepted_run: { mode: "host-default", state: "settled" as const, plan_active: false },
  },
  budget: {
    tracking: "available" as const,
    pricing: "priced" as const,
    message_guard: "disabled" as const,
    session_guard: "within" as const,
    monthly_guard: "near" as const,
    pre_turn_guard: "enabled" as const,
  },
  actions: [],
};

function agentControls() {
  return (
    <AgentControlsSettings
      projection={projection}
      loading={false}
      failed={false}
      permissionModeDraft={null}
      onPermissionModeChange={() => undefined}
      onRefresh={() => undefined}
    />
  );
}

describe("status words", () => {
  it("keeps the raw English words in English", () => {
    render(agentControls());

    for (const word of ["priced", "available", "disabled", "within", "near", "enabled", "ask", "host-default"]) {
      expect(screen.getAllByText(word).length, word).toBeGreaterThan(0);
    }
  });

  it("translates them, and the word run, in Traditional Chinese", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        {agentControls()}
      </PresentationI18nProvider>,
    );

    for (const word of ["已計價", "可用", "已停用", "額度內", "接近上限", "已啟用", "詢問", "主機預設"]) {
      expect(screen.getAllByText(word).length, word).toBeGreaterThan(0);
    }
    for (const word of ["priced", "available", "disabled", "within", "host-default"]) {
      expect(screen.queryByText(word), word).toBeNull();
    }
  });

  it("shows a value it has no word for as it is", () => {
    expect(statusLabel((key) => key, "from-the-future")).toBe("from-the-future");
  });

  it("translates the model default's status", async () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <ModelDefaultSettings
          canMutate
          service={{
            listModels: async () => [],
            getDefault: async () => ({ model_id: null, label: null, status: "fallback" }),
            setDefault: async () => ({ status: "ok" }) as never,
            clearDefault: async () => ({ status: "ok" }) as never,
          }}
        />
      </PresentationI18nProvider>,
    );

    expect(await screen.findByText("備用")).toBeInTheDocument();
    expect(screen.queryByText("fallback")).toBeNull();
  });
});
