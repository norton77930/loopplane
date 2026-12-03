import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AuditView } from "../components/AuditView";
import { CapabilitySettingsView } from "../components/CapabilitySettingsView";
import { CoworkShell } from "../components/CoworkShell";
import { InspectionPanel } from "../components/InspectionPanel";
import { InspectionSidebar } from "../components/InspectionSidebar";
import { PresentationI18nProvider } from "../i18n/i18n";
import { createEmptyWorkspace, openPane } from "../panes/state";

// A Chinese reader must not meet product-supplied English. A host with no messages of its own
// still gets Chinese from the shared vocabulary, so that is the layer these tests exercise.
const HOST = { en: {}, "zh-TW": {} };
const inZhTw = (ui: React.ReactElement) =>
  render(
    <PresentationI18nProvider messages={HOST} defaultLocale="zh-TW">
      {ui}
    </PresentationI18nProvider>,
  );
const hasLatinWord = (text: string) => /[A-Za-z]{3,}/.test(text);

describe("shared components in zh-TW", () => {
  it("renders the turn audit in Chinese", () => {
    const entries = [
      {
        audit_id: "a1",
        session_id: "s1",
        turn_ordinal: 1,
        checkpoint_sequence: 7,
        recorded_at: null,
        state: "completed" as const,
        termination_reason: "natural-completion",
        turns_taken: 2,
      },
    ];
    const { container, rerender } = inZhTw(<AuditView entries={entries} />);
    expect(screen.getByRole("region", { name: "回合稽核" })).toBeInTheDocument();
    expect(hasLatinWord(container.textContent ?? ""), container.textContent ?? "").toBe(false);

    rerender(
      <PresentationI18nProvider messages={HOST} defaultLocale="zh-TW">
        <AuditView entries={[]} />
      </PresentationI18nProvider>,
    );
    expect(screen.getByText("沒有稽核紀錄。")).toBeInTheDocument();
    rerender(
      <PresentationI18nProvider messages={HOST} defaultLocale="zh-TW">
        <AuditView entries={[]} loading />
      </PresentationI18nProvider>,
    );
    expect(screen.getByRole("status")).toHaveTextContent("正在載入回合稽核…");
    rerender(
      <PresentationI18nProvider messages={HOST} defaultLocale="zh-TW">
        <AuditView entries={[]} failed />
      </PresentationI18nProvider>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("無法使用回合稽核。");
  });

  it("labels the inspection panel's rows and statuses in Chinese", () => {
    const { container } = inZhTw(
      <InspectionPanel
        inspection={{
          sessionId: "s1",
          skills: [],
          tools: [],
          mcp: [],
          memory: [],
          unavailable: false,
          cost: { status: "unpriced" },
          context: { status: "unavailable" },
          uploads: { status: "available" },
          artifacts: { status: "read_only" },
        }}
      />,
    );
    const labels = Array.from(container.querySelectorAll("dt")).map((node) => node.textContent);
    expect(labels).toEqual(["技能", "工具", "MCP", "成本", "情境", "上傳", "成品"]);
    const values = Array.from(container.querySelectorAll("dd")).map((node) => node.textContent);
    expect(values.slice(3)).toEqual(["未計價", "無法使用", "可用", "唯讀"]);
  });

  it("says the inspection is unavailable in Chinese", () => {
    inZhTw(<InspectionPanel inspection={null} />);
    expect(screen.getByRole("status")).toHaveTextContent("無法檢視。");
  });

  it("names the inspection sidebar in Chinese", () => {
    inZhTw(<InspectionSidebar />);
    expect(screen.getByRole("complementary", { name: "檢視" })).toBeInTheDocument();
  });

  it("names the pane tabs in Chinese", () => {
    let workspace = createEmptyWorkspace();
    workspace = openPane(workspace, { paneId: "one", sessionId: "s1", title: "One" });
    inZhTw(
      <CoworkShell
        workspace={workspace}
        onFocusPane={vi.fn()}
        onClosePane={vi.fn()}
        onRequestInteractive={vi.fn()}
      >
        <main>x</main>
      </CoworkShell>,
    );
    expect(screen.getByRole("tablist", { name: "已開啟的工作階段" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "關閉 One" })).toBeInTheDocument();
  });

  it("explains an unavailable capability status, and labels the status list, in Chinese", () => {
    const common = {
      title: "設定",
      categoriesLabel: "分類",
      backLabel: "返回",
      tabs: [{ id: "a", label: "A" }],
      renderTab: () => null,
    };
    const { rerender } = inZhTw(<CapabilitySettingsView {...common} capabilities={null} />);
    expect(screen.getByRole("status")).toHaveTextContent("無法使用功能狀態。");

    rerender(
      <PresentationI18nProvider messages={HOST} defaultLocale="zh-TW">
        <CapabilitySettingsView
          {...common}
          capabilities={[
            { id: "mcp", label: "MCP", available: true, status: "available", actions: [] },
            { id: "x", label: "X", available: false, status: undefined, actions: [] },
          ] as never}
        />
      </PresentationI18nProvider>,
    );
    const list = screen.getByLabelText("功能狀態");
    expect(list).toHaveTextContent("可用");
    expect(list).toHaveTextContent("無法使用");
  });
});
