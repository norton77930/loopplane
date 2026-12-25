import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { InspectionFoot, type InspectionFootItem } from "../components/InspectionFoot";
import { PresentationI18nProvider, useTranslation } from "../i18n/i18n";
import { inspectionFootItems, type InspectionFootInput } from "../inspectionFoot";

const HOST = { en: {}, "zh-TW": {} };
const inLocale = (locale: string, ui: React.ReactElement) =>
  render(
    <PresentationI18nProvider messages={HOST} defaultLocale={locale}>
      {ui}
    </PresentationI18nProvider>,
  );
const hasLatinWord = (text: string) => /[A-Za-z]{3,}/.test(text);

const ITEMS: InspectionFootItem[] = [
  { id: "model", label: "Model", value: "claude-sonnet-5-5" },
  { id: "cost", label: "Cost this conversation", value: "$0.042" },
  { id: "tools", label: "Tools", value: "7 available" },
  { id: "uploads", label: "Uploads", value: null },
  { id: "artifacts", label: "Artifacts", value: null },
  { id: "schedules", label: "Schedules", value: null },
  { id: "monthly", label: "Month-to-date spend", value: null },
];

describe("InspectionFoot", () => {
  it("is folded to the model, the cost and the context bar until it is opened", () => {
    inLocale("en", <InspectionFoot model="claude-sonnet-5-5" cost="$0.042" contextPercent={38} items={ITEMS} />);
    const head = screen.getByRole("button", { name: "Inspection" });
    const section = screen.getByRole("region", { name: "Inspection" });
    expect(head).toHaveAttribute("aria-expanded", "false");
    expect(section).toHaveTextContent("claude-sonnet-5-5");
    expect(section).toHaveTextContent("$0.042");
    expect(section).toHaveTextContent("38%");
    expect(screen.queryByText("Cost this conversation")).not.toBeInTheDocument();
    fireEvent.click(head);
    expect(head).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Cost this conversation")).toBeInTheDocument();
  });

  it("opens from its summary line as well as from its button", () => {
    inLocale("en", <InspectionFoot model="claude-sonnet-5-5" items={ITEMS} />);
    fireEvent.click(screen.getByText("claude-sonnet-5-5"));
    expect(screen.getByRole("button", { name: "Inspection" })).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(screen.getByRole("button", { name: "Inspection" }));
    expect(screen.getByRole("button", { name: "Inspection" })).toHaveAttribute("aria-expanded", "false");
  });

  it("reads a note aloud while it is folded", () => {
    inLocale("en", <InspectionFoot model="claude-sonnet-5-5" note="Busy: pane p1 holds the lease" />);
    expect(screen.getByRole("status")).toHaveTextContent("Busy: pane p1 holds the lease");
  });

  it("lists the available items and folds the unavailable ones into one line with their count", () => {
    inLocale("en", <InspectionFoot model="claude-sonnet-5-5" cost="$0.042" items={ITEMS} />);
    fireEvent.click(screen.getByRole("button", { name: /Inspection/ }));
    const rows = screen.getAllByRole("term").map((node) => node.textContent);
    expect(rows).toEqual(["Model", "Cost this conversation", "Tools"]);
    const line = screen.getByRole("button", { name: "4 items unavailable" });
    expect(line).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Uploads")).not.toBeInTheDocument();
    fireEvent.click(line);
    expect(line).toHaveAttribute("aria-expanded", "true");
    const unavailable = screen.getByRole("list", { name: "4 items unavailable" });
    expect(within(unavailable).getAllByRole("listitem").map((node) => node.textContent)).toEqual([
      "Uploads",
      "Artifacts",
      "Schedules",
      "Month-to-date spend",
    ]);
  });

  it("says one item in the singular and leaves the line out when everything is available", () => {
    const { unmount } = inLocale("en", <InspectionFoot items={[ITEMS[0]!, { id: "uploads", label: "Uploads", value: null }]} />);
    fireEvent.click(screen.getByRole("button", { name: /Inspection/ }));
    expect(screen.getByRole("button", { name: "1 item unavailable" })).toBeInTheDocument();
    unmount();
    inLocale("en", <InspectionFoot items={[ITEMS[0]!]} />);
    fireEvent.click(screen.getByRole("button", { name: /Inspection/ }));
    expect(screen.queryByRole("button", { name: /unavailable/ })).not.toBeInTheDocument();
  });

  it("shows the context use as a bar with its percentage, and a warning near the limit", () => {
    const { unmount } = inLocale("en", <InspectionFoot contextPercent={38} />);
    expect(screen.getByRole("progressbar", { name: "Context used" })).toHaveAttribute("aria-valuenow", "38");
    unmount();
    inLocale("en", <InspectionFoot contextPercent={96} />);
    expect(screen.getByRole("progressbar", { name: "Context used" })).toHaveAttribute("data-hot", "true");
  });

  it("draws no bar when the host cannot say how much of the context is used", () => {
    inLocale("en", <InspectionFoot model="claude-sonnet-5-5" />);
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("reads in Traditional Chinese with the count in the folded line", () => {
    inLocale(
      "zh-TW",
      <InspectionFoot
        items={[
          { id: "model", label: "模型", value: "claude-sonnet-5-5" },
          { id: "uploads", label: "上傳檔案", value: null },
          { id: "artifacts", label: "產出物", value: null },
        ]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /檢視/ }));
    expect(screen.getByRole("button", { name: "2 項無法取得" })).toBeInTheDocument();
  });
});

const BASE: InspectionFootInput = {
  t: (key) => key,
  model: "claude-sonnet-5-5",
  cost: { status: "priced", usd: "0.042" },
  monthly: { status: "unavailable", usd: null },
  folder: "loopplane",
  contextPercent: null,
  inspection: {
    sessionId: "s1",
    skills: [],
    tools: [
      { name: "read_file", available: true },
      { name: "grep", available: true },
      { name: "run_command", available: false },
    ],
    mcp: [],
    memory: [],
    cost: { status: "unavailable" },
    context: { status: "unavailable" },
    uploads: { status: "unavailable" },
    artifacts: { status: "unavailable" },
    unavailable: false,
  },
  agentControls: {
    sessionId: "s1",
    defaultMode: null,
    selectableModes: [],
    activeRun: null,
    lastAcceptedRun: null,
    budget: { tracking: "tracked", pricing: "priced", sessionGuard: "off", monthlyGuard: "off" },
    actions: [],
    unavailable: false,
  },
  capabilities: [
    { id: "cost", label: "Cost", available: false, actions: [], status: "unavailable" },
    { id: "schedules", label: "Schedules", available: false, actions: [], status: "unavailable" },
  ],
};

/** The projection, worded the way a host's own translation would word it. */
function Projection({ locale, input }: { locale: string; input: Partial<InspectionFootInput> }) {
  return (
    <PresentationI18nProvider messages={HOST} defaultLocale={locale}>
      <Words input={input} />
    </PresentationI18nProvider>
  );
}
function Words({ input }: { input: Partial<InspectionFootInput> }) {
  const { t } = useTranslation();
  const items = inspectionFootItems({ ...BASE, ...input, t });
  return (
    <InspectionFoot
      model={input.model === undefined ? BASE.model : input.model}
      items={items}
    />
  );
}

describe("what the foot lists", () => {
  it.each([
    ["en", "Cost since opened again", "$0.006"],
    ["zh-TW", "重新開啟後的花費", "US$0.006"],
  ])("says that the cost counts from the reopening (%s)", (locale, label, figure) => {
    render(<Projection locale={locale} input={{ cost: { status: "priced", usd: "0.006" }, costSinceReopened: true }} />);
    fireEvent.click(document.querySelector<HTMLElement>(".inspection-foot-title")!);
    expect(screen.getByText(label).nextSibling).toHaveTextContent(figure);
  });

  it("lists Cost once, however many places the host knows it from", () => {
    render(<Projection locale="en" input={{}} />);
    fireEvent.click(screen.getByRole("button", { name: /Inspection/ }));
    const labels = screen.getAllByRole("term").map((node) => node.textContent);
    expect(labels.filter((label) => /cost/i.test(label ?? ""))).toEqual(["Cost this conversation"]);
    expect(screen.getByText("$0.042")).toBeInTheDocument();
    // No host can say how much of the context is used yet, so it is folded away with the rest.
    expect(screen.getByRole("button", { name: "5 items unavailable" })).toBeInTheDocument();
    expect(screen.getAllByRole("term").map((node) => node.textContent)).not.toContain("Context used");
  });

  it("never shows an internal value: the mode, the pricing and the tool count are words", () => {
    render(
      <Projection
        locale="en"
        input={{ agentControls: { ...BASE.agentControls!, defaultMode: "acceptEdits" }, cost: { status: "unknown", usd: null } }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Inspection/ }));
    expect(screen.getByText("2 available")).toBeInTheDocument();
    expect(screen.queryByText("acceptEdits")).not.toBeInTheDocument();
    expect(screen.queryByText("unknown")).not.toBeInTheDocument();
  });

  it("puts an unknown mode and a cost nobody knows among the unavailable items, not on screen raw", () => {
    render(
      <Projection
        locale="en"
        input={{ agentControls: { ...BASE.agentControls!, defaultMode: "someFutureMode" }, cost: { status: "unknown", usd: null } }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Inspection/ }));
    expect(screen.queryByText("someFutureMode")).not.toBeInTheDocument();
    expect(screen.getAllByRole("term").map((node) => node.textContent)).not.toContain("Cost this conversation");
  });

  it("has no English value in Traditional Chinese", () => {
    render(
      <Projection
        locale="zh-TW"
        input={{
          cost: { status: "partially_unpriced", usd: "0.042" },
          monthly: { status: "available", usd: "12.50" },
          agentControls: { ...BASE.agentControls!, defaultMode: "acceptEdits" },
          inspection: { ...BASE.inspection!, uploads: { status: "available" }, artifacts: { status: "read_only" } },
          capabilities: [{ id: "schedules", label: "Schedules", available: true, actions: [], status: "available" }],
        }}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /檢視/ }));
    const rows = screen.getAllByRole("definition").map((node) => node.textContent ?? "");
    // Identifiers (the model, the folder's name) are the only Latin text a reader should meet.
    const words = rows.filter((text) => text !== "claude-sonnet-5-5" && text !== "loopplane");
    expect(words.filter(hasLatinWord), words.join(" | ")).toEqual([]);
    expect(rows).toContain("2 個可用");
    expect(rows.some((text) => text.includes("0.042") && text.includes("部分"))).toBe(true);
  });
});
