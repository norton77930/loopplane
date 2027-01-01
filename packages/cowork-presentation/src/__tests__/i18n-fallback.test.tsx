import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ApprovalDock } from "../components/ApprovalDock";
import { __fallbackMessages, PresentationI18nProvider, useTranslation } from "../i18n/i18n";

describe("shared vocabulary fallback", () => {
  it("reaches a host that supplies its own messages", () => {
    // A host passing `messages` replaces the default map entirely. Without the
    // vocabulary as a last layer this rendered the raw keys — "approval.allow",
    // "tool.run_command" — to every host that had not copied them in.
    render(
      <PresentationI18nProvider messages={{ en: { "some.other.key": "x" } }}>
        <ApprovalDock toolName="run_command" onDecide={() => undefined} />
      </PresentationI18nProvider>,
    );

    expect(screen.getByText("Allow")).toBeInTheDocument();
    expect(screen.getByText("Allow for this conversation")).toBeInTheDocument();
    expect(
      screen.getByText(/runs a command on this computer/i),
    ).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/approval\.|tool\./);
  });

  it("reaches the package's default English map for a host with its own messages", () => {
    // "empty.title" and "agentControls.*" live only in the default map, which a
    // host that passes `messages` replaces; they rendered as the raw key.
    function Probe() {
      const { t } = useTranslation();
      return <p>{`${t("empty.title")} | ${t("agentControls.title")}`}</p>;
    }
    render(
      <PresentationI18nProvider messages={{ en: { "some.other.key": "x" } }}>
        <Probe />
      </PresentationI18nProvider>,
    );

    expect(
      screen.getByText("Start a conversation | Agent controls"),
    ).toBeInTheDocument();
  });

  it("lets a host override the shared wording for its own locale", () => {
    render(
      <PresentationI18nProvider
        messages={{ en: { "approval.allow": "Permit" } }}
      >
        <ApprovalDock toolName="read_file" onDecide={() => undefined} />
      </PresentationI18nProvider>,
    );

    expect(screen.getByText("Permit")).toBeInTheDocument();
    expect(screen.queryByText("Allow")).not.toBeInTheDocument();
  });

  it("names no session, workspace or project in the default map either", () => {
    // A host with no English of its own (Desktop) shows these as they are.
    const OUT_EN = /\b(session|workspace|project)s?\b/i;
    const OUT_ZH = /工作階段|工作區|專案|會話/;
    // Both lists for every locale: the map has only English today (#86).
    const bad = Object.entries(__fallbackMessages).flatMap(([locale, map]) =>
      Object.entries(map)
        .filter(([, value]) => OUT_EN.test(value) || OUT_ZH.test(value))
        .map(([key]) => `${locale}:${key}`),
    );
    expect(bad).toEqual([]);
  });
});
