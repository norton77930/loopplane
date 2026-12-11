import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ActivityColumn } from "../components/ActivityColumn";
import { ApprovalDock } from "../components/ApprovalDock";
import { AppShell } from "../components/AppShell";
import { CoworkShell } from "../components/CoworkShell";
import { QuestionDock } from "../components/QuestionDock";
import { createEmptyWorkspace, openPane } from "../panes/state";
import { initialState, reduce, userPrompt, type RawEvent } from "../state/chat";

// Where a waiting approval or question shows, and that it can always be reached: in the
// activity column; in a narrow window where the column is folded; and on the settings screen,
// which has no column.

const waiting = <ApprovalDock toolName="write_file" input={{ path: "a.md", content: "x" }} onDecide={vi.fn()} onStopRun={vi.fn()} />;

function shell(props: { attention?: boolean; waiting?: boolean; bare?: boolean }) {
  return (
    <AppShell
      rail={<nav aria-label="Rail" />}
      sidebar={<p>list</p>}
      sidebarOpen={false}
      header={<h1>Title</h1>}
      composer={<textarea aria-label="Prompt" />}
      panel={<ActivityColumn chat={initialState} top={props.attention ? waiting : undefined} />}
      attention={props.attention}
      waiting={props.waiting ? waiting : undefined}
      bare={props.bare}
    >
      <p>transcript</p>
    </AppShell>
  );
}

const frame = () => document.querySelector(".shell") as HTMLElement;

describe("a waiting approval in the activity column", () => {
  it("is the first thing in the column, above the timeline", () => {
    render(shell({ attention: true }));

    const column = screen.getByRole("complementary", { name: "Activity" });
    const block = within(column).getByTestId("approval");
    const hint = column.querySelector(".activity-hint")!;
    expect(block.compareDocumentPosition(hint) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("leaves the transcript where it is, readable beside it", () => {
    render(shell({ attention: true }));

    expect(screen.getByText("transcript")).toBeVisible();
    expect(screen.getByText("transcript").closest(".activity-column")).toBeNull();
  });
});

describe("a waiting approval where the activity column is folded away", () => {
  it("opens the column when it arrives, so the block can take focus", () => {
    const { rerender } = render(shell({ attention: false }));
    expect(frame()).toHaveAttribute("data-activity-open", "false");

    rerender(shell({ attention: true }));

    expect(frame()).toHaveAttribute("data-activity-open", "true");
    expect(frame()).toHaveAttribute("data-attention", "true");
    expect(screen.getByRole("button", { name: /Activity/ })).toHaveAttribute("aria-expanded", "true");
    expect(document.activeElement).toBe(screen.getByTestId("approval"));
  });

  it("says on the toggle that something is waiting", () => {
    render(shell({ attention: true }));

    expect(screen.getByRole("button", { name: /Activity/ })).toHaveTextContent("Waiting for your approval");
  });

  it("lets the person fold the column again once it has been answered", () => {
    const { rerender } = render(shell({ attention: true }));
    rerender(shell({ attention: false }));

    fireEvent.click(screen.getByRole("button", { name: /Activity/ }));

    expect(frame()).toHaveAttribute("data-activity-open", "false");
    expect(frame()).toHaveAttribute("data-attention", "false");
  });

  it("opens it for a question too", () => {
    const question = <QuestionDock prompt="Which?" options={["A"]} onAnswer={vi.fn()} />;
    const { rerender } = render(
      <AppShell rail={<nav />} sidebar={null} sidebarOpen={false} header={<h1>T</h1>} composer={null} panel={<p>col</p>} attention={false}>
        <p>t</p>
      </AppShell>,
    );
    rerender(
      <AppShell rail={<nav />} sidebar={null} sidebarOpen={false} header={<h1>T</h1>} composer={null} panel={<>{question}</>} attention>
        <p>t</p>
      </AppShell>,
    );

    expect(frame()).toHaveAttribute("data-activity-open", "true");
    expect(document.activeElement).toBe(screen.getByRole("checkbox", { name: "A" }));
  });
});

describe("a waiting approval while the settings screen is open", () => {
  it("is shown above the settings screen, where the column is not drawn", () => {
    render(shell({ bare: true, waiting: true, attention: true }));

    expect(screen.queryByRole("complementary", { name: "Activity" })).toBeNull();
    expect(screen.getByTestId("approval")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Stop run" })).toBeEnabled();
  });

  it("is answered from there, and the screen goes on as it was", () => {
    const onDecide = vi.fn();
    render(
      <AppShell
        rail={<nav />}
        sidebar={null}
        header={null}
        composer={null}
        bare
        waiting={<ApprovalDock toolName="t" onDecide={onDecide} />}
      >
        <p>settings body</p>
      </AppShell>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Deny" }));

    expect(onDecide).toHaveBeenCalledWith({ allow: false });
    expect(screen.getByText("settings body")).toBeInTheDocument();
  });

  it("is not drawn twice while the column shows it", () => {
    render(shell({ bare: false, waiting: true, attention: true }));

    expect(screen.getAllByTestId("approval")).toHaveLength(1);
  });
});

describe("the same, in the multi-pane shell", () => {
  it("shows a waiting block above the settings screen", () => {
    let workspace = createEmptyWorkspace();
    workspace = openPane(workspace, { paneId: "one", sessionId: "s1", title: "One" });
    render(
      <CoworkShell
        workspace={workspace}
        rail={<nav />}
        bare
        waiting={waiting}
        rightSidebar={<p>col</p>}
        onFocusPane={vi.fn()}
        onClosePane={vi.fn()}
        onRequestInteractive={vi.fn()}
      >
        <p>settings body</p>
      </CoworkShell>,
    );

    expect(screen.getByTestId("approval")).toBeInTheDocument();
  });

  it("opens a folded column for a waiting block", () => {
    let workspace = createEmptyWorkspace();
    workspace = openPane(workspace, { paneId: "one", sessionId: "s1", title: "One" });
    const props = { workspace, rail: <nav />, onFocusPane: vi.fn(), onClosePane: vi.fn(), onRequestInteractive: vi.fn() };
    const { rerender } = render(<CoworkShell {...props} rightSidebar={<p>col</p>}><p>b</p></CoworkShell>);
    rerender(<CoworkShell {...props} attention rightSidebar={<p>col</p>}><p>b</p></CoworkShell>);

    expect(document.querySelector(".shell")).toHaveAttribute("data-activity-open", "true");
  });
});

describe("focus after the waiting block is answered with nothing to go back to", () => {
  // The composer is off while a run goes, so focus was on the page when the block came. It
  // stays in the activity column, at the first tool entry, rather than falling to the page.
  it("lands on the column's first tool entry", () => {
    const events: RawEvent[] = [
      { type: "tool-call-started", payload: { call_id: "c1", tool_name: "grep", input: { pattern: "x" } } },
      { type: "tool-call-completed", payload: { call_id: "c1", outcome: "success", outputs: [{ kind: "text", text: "1 match" }] } },
    ];
    const chat = events.reduce((state, event, index) => reduce(state, event, 2_000_000 + index * 1000), userPrompt(initialState, "go", 1_000_000));
    const onDecide = vi.fn();
    render(
      <ActivityColumn
        chat={chat}
        top={<ApprovalDock toolName="write_file" input={{ path: "a.md", content: "x" }} onDecide={onDecide} />}
      />,
    );

    fireEvent.click(within(screen.getByTestId("approval")).getByRole("button", { name: "Deny" }));

    expect(onDecide).toHaveBeenCalledWith({ allow: false });
    expect(document.activeElement).toBe(document.querySelector(".timeline-entry button"));
  });
});
