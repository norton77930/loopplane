import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ActivityColumn } from "../components/ActivityColumn";
import { ApprovalDock, type ApprovalDockProps } from "../components/ApprovalDock";
import { PresentationI18nProvider } from "../i18n/i18n";
import { inspectionFootItems } from "../inspectionFoot";
import type { PresentationAgentControls } from "../models";
import { fileChangeGrantChanged, initialState, reduce, userPrompt, type ChatState, type RawEvent } from "../state/chat";
import { permissionPostureLabel } from "../vocabulary";

const ev = (type: string, payload: unknown): RawEvent => ({ type, payload });
const started = (id: string, name = "edit_file", path = "a.py") => ev("tool-call-started", { call_id: id, tool_name: name, input: { path } });
const done = (id: string, outcome: "success" | "failure" = "success") => ev("tool-call-completed", { call_id: id, outcome, outputs: [] });
const asked = (id: string, offered?: boolean | null) =>
  ev("approval-requested", { request_id: `r-${id}`, call_id: id, tool_name: "edit_file", input_summary: "a.py", ...(offered === undefined ? {} : { session_grant_offered: offered }) });
const resolved = (granted?: boolean | null) =>
  ev("approval-resolved", { request_id: "r", decision: "allow", scope: "session", ...(granted === undefined ? {} : { file_changes_granted: granted }) });

const chatOf = (events: RawEvent[], from: ChatState = userPrompt(initialState, "go", 0)): ChatState =>
  events.reduce((state, event) => reduce(state, event, 1000), from);

const notAsked = (chat: ChatState) =>
  chat.entries.flatMap((entry) => (entry.kind === "tool" && entry.notAsked ? [entry.callId] : []));

function inLocale(ui: React.ReactElement, locale = "en") {
  return render(
    <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale={locale}>
      {ui}
    </PresentationI18nProvider>,
  );
}

describe("the file-change grant in the conversation's state", () => {
  it("is told by approval-resolved only, and absent or null is no news", () => {
    expect(chatOf([]).fileChangesGranted).toBeUndefined();
    const on = chatOf([resolved(true)]);
    expect(on.fileChangesGranted).toBe(true);
    expect(chatOf([resolved(), resolved(null)], on).fileChangesGranted).toBe(true);
    expect(chatOf([resolved(false)], on).fileChangesGranted).toBe(false);
    expect(chatOf([resolved(), resolved(null)]).fileChangesGranted).toBeUndefined();
  });

  it("carries whether the request offers it, and leaves it out when the event does not say", () => {
    expect(chatOf([started("c1"), asked("c1", true)]).pendingApproval?.sessionGrantOffered).toBe(true);
    expect(chatOf([started("c1"), asked("c1", false)]).pendingApproval?.sessionGrantOffered).toBe(false);
    expect(chatOf([started("c1"), asked("c1", null)]).pendingApproval).not.toHaveProperty("sessionGrantOffered");
    expect(chatOf([started("c1"), asked("c1")]).pendingApproval).not.toHaveProperty("sessionGrantOffered");
  });

  it.each(["allow", "deny"])("leaves another call's request alone when the approval model answers (%s)", (decision) => {
    const asking = chatOf([started("c1"), asked("c1", true)]);
    const byModel = ev("approval-resolved", {
      request_id: "r-model",
      call_id: "c2",
      resolution_source: "model",
      decision,
      scope: "once",
      review_reason: decision === "allow" ? "requested" : "unclear",
      file_changes_granted: null,
    });
    const after = chatOf([started("c2", "run_command"), byModel], asking);
    expect(after.pendingApproval).toEqual(asking.pendingApproval);
    expect(after.fileChangesGranted).toBeUndefined();
  });

  it("marks the write and edit calls made while it is on without an approval request", () => {
    const chat = chatOf([
      started("c1"),
      asked("c1", true),
      resolved(true),
      done("c1"),
      started("c2"),
      done("c2"),
      started("c3", "write_file"),
      done("c3"),
      started("c4", "grep"),
      done("c4"),
      // A file that asks every time: it asked, so it is not marked.
      started("c5"),
      asked("c5", false),
      resolved(true),
      done("c5"),
    ]);
    expect(notAsked(chat)).toEqual(["c2", "c3"]);
  });

  it("marks a call that had already started, unasked, when the grant came on", () => {
    const chat = chatOf([started("c1"), started("c2"), asked("c1", true), resolved(true), done("c1"), done("c2")]);
    expect(notAsked(chat)).toEqual(["c2"]);
  });

  it("stops marking once it is taken back, and keeps the marks already made", () => {
    const on = chatOf([resolved(true), started("c1"), done("c1")]);
    const off = fileChangeGrantChanged(on, false);
    expect(off.fileChangesGranted).toBe(false);
    expect(notAsked(chatOf([started("c2"), done("c2")], off))).toEqual(["c1"]);
  });
});

describe("the mark in the activity column", () => {
  it("is on a finished change made without asking, and not on a failed one", () => {
    const chat = chatOf([resolved(true), started("c1"), done("c1"), started("c2"), done("c2", "failure")]);
    inLocale(<ActivityColumn chat={chat} />);
    const cards = screen.getAllByTestId("tool-card");
    expect(cards[0]).toHaveTextContent("Not asked");
    expect(cards[1]).not.toHaveTextContent("Not asked");
  });

  it("is in the reader's language", () => {
    const chat = chatOf([resolved(true), started("c1"), done("c1")]);
    inLocale(<ActivityColumn chat={chat} />, "zh-TW");
    expect(screen.getByTestId("tool-card")).toHaveTextContent("未詢問");
  });

  it("is absent where the runtime says nothing of a grant", () => {
    inLocale(<ActivityColumn chat={chatOf([started("c1"), asked("c1"), resolved(), done("c1")])} />);
    expect(screen.getByTestId("tool-card")).not.toHaveTextContent("Not asked");
  });
});

describe("the approval block's offer", () => {
  const dock = (props: Partial<ApprovalDockProps> = {}) => (
    <ApprovalDock toolName="edit_file" input={{ path: "a.py" }} offerSessionScope={false} initialFocus="deny" onDecide={vi.fn()} {...props} />
  );
  const offer = (request: string, folder: string | undefined = "loopplane") => ({ request, offered: true, ...(folder ? { folder } : {}) });

  it("is an unticked box above the buttons, with focus left on Deny", () => {
    inLocale(dock({ sessionGrant: offer("r1") }));
    const box = screen.getByRole("checkbox", { name: /Don't ask me again about file changes in the loopplane folder in this conversation/ });
    expect(box).not.toBeChecked();
    expect(screen.getByText("You can take this back at any time. It ends when you close the conversation.")).toBeInTheDocument();
    const actions = document.querySelector(".dock-actions")!;
    expect(box.compareDocumentPosition(actions) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("button", { name: "Deny" })).toHaveFocus();
  });

  it("allows once while unticked, and for the conversation once ticked", () => {
    const onDecide = vi.fn();
    inLocale(dock({ sessionGrant: offer("r1"), onDecide }));
    fireEvent.click(screen.getByRole("button", { name: "Allow" }));
    expect(onDecide).toHaveBeenLastCalledWith({ allow: true, scope: "once" });

    fireEvent.click(screen.getByRole("checkbox"));
    expect(screen.queryByRole("button", { name: "Allow" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Allow, and stop asking" }));
    expect(onDecide).toHaveBeenLastCalledWith({ allow: true, scope: "session" });
    fireEvent.click(screen.getByRole("button", { name: "Deny" }));
    expect(onDecide).toHaveBeenLastCalledWith({ allow: false });
  });

  it("starts unticked again for the next request", () => {
    const wrap = (request: string) => (
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="en">
        {dock({ sessionGrant: offer(request) })}
      </PresentationI18nProvider>
    );
    const view = render(wrap("r1"));
    fireEvent.click(screen.getByRole("checkbox"));
    view.rerender(wrap("r2"));
    expect(screen.getByRole("checkbox")).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Allow" })).toBeInTheDocument();
  });

  it("names no folder when none is known, in both languages", () => {
    inLocale(dock({ sessionGrant: offer("r1", "") }), "zh-TW");
    const box = screen.getByRole("checkbox", { name: /^這個對話裡，檔案變更都不再問我/ });
    expect(box.closest("label")!.textContent).not.toContain("資料夾");
  });

  it("says why a file asks every time, and offers no box", () => {
    inLocale(dock({ sessionGrant: { request: "r1", offered: false, folder: "loopplane" } }), "zh-TW");
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(document.querySelector(".dock-guard")!.textContent).toBe(
      "這個檔案每次都會問。它可能會自動執行，所以不在「不再詢問」的範圍內。",
    );
  });

  it("offers nothing and says nothing where the event does not say", () => {
    inLocale(dock());
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(document.querySelector(".dock-guard")).toBeNull();
  });
});

describe("the posture while the grant is on", () => {
  const controls = (mode: string | null): PresentationAgentControls => ({
    sessionId: "s1",
    defaultMode: mode,
    selectableModes: [],
    activeRun: null,
    lastAcceptedRun: null,
    budget: { tracking: "unknown", pricing: "unpriced", sessionGuard: "unknown", monthlyGuard: "unknown" },
    actions: [],
    unavailable: false,
  });

  it("no longer says that every action asks first", () => {
    expect(permissionPostureLabel(controls(null), { fileChangesGranted: true })).toBe("posture.fileChangesNotAsked");
    expect(permissionPostureLabel(null, { fileChangesGranted: true })).toBe("posture.fileChangesNotAsked");
    // The runtime's own id for the asking mode says the same thing as no mode.
    expect(permissionPostureLabel(controls("default"), { fileChangesGranted: true })).toBe("posture.fileChangesNotAsked");
    expect(permissionPostureLabel(controls("default"))).toBe("default");
    expect(permissionPostureLabel(controls("plan"), { fileChangesGranted: true })).toBe("posture.plan");
    expect(permissionPostureLabel(controls(null), { fileChangesGranted: false })).toBe("posture.asksFirst");
  });

  it("says so in the inspection section too", () => {
    const items = inspectionFootItems({ t: (key) => key, agentControls: controls(null), fileChangesGranted: true });
    expect(items.find((item) => item.id === "approval")?.value).toBe("posture.fileChangesNotAsked");
  });
});
