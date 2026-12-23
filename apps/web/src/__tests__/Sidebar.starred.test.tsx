import { act, fireEvent, render, screen } from "@testing-library/react";

import type { SessionSummary } from "../api/types";
import { Sidebar } from "../components/Sidebar";
import { I18nProvider } from "../i18n/i18n";

const session = (id: string, over: Partial<SessionSummary> = {}): SessionSummary => ({
  session_id: id,
  label: id,
  last_active_at: new Date().toISOString(),
  created_at: new Date().toISOString(),
  starred: false,
  ...over,
});

const EARLIER = "2020-01-01T00:00:00Z";

/** Each group as it is read: its heading, then its conversations in order. */
const drawn = () =>
  [...document.querySelectorAll(".conversation-group")].map((group) => [
    group.querySelector(".conversation-group-title")?.textContent,
    ...[...group.querySelectorAll(".conversation-title")].map((title) => title.textContent),
  ]);

const sidebar = (sessions: SessionSummary[], over: Partial<Parameters<typeof Sidebar>[0]> = {}) => (
  <Sidebar
    sessions={sessions}
    activeId={null}
    onOpen={() => undefined}
    onNew={() => undefined}
    onToggleStar={() => undefined}
    onSearch={() => undefined}
    {...over}
  />
);

const star = (name: string) => screen.getByRole("button", { name: new RegExp(`^(Unstar|Star) conversation ${name}$`) });

describe("Sidebar starred conversations", () => {
  afterEach(() => localStorage.clear());

  it("lists them first in their own group, in the order given, and not again under their day", () => {
    render(sidebar([session("new"), session("kept", { starred: true }), session("old-kept", { starred: true, last_active_at: EARLIER })]));

    expect(drawn()).toEqual([
      ["Starred", "kept", "old-kept"],
      ["Today", "new"],
    ]);
    expect(screen.getAllByText("kept")).toHaveLength(1);
  });

  it("has no group when nothing is starred", () => {
    render(sidebar([session("new")]));
    expect(screen.queryByText("Starred")).toBeNull();
  });

  it("groups the matches of a search the same way", () => {
    const { rerender } = render(sidebar([session("alpha"), session("other")]));
    fireEvent.change(screen.getByLabelText("Search conversations"), { target: { value: "alp" } });
    rerender(sidebar([session("alpha"), session("alps", { starred: true })]));

    expect(drawn()).toEqual([
      ["Starred", "alps"],
      ["Today", "alpha"],
    ]);
  });

  it("names the group in Traditional Chinese", () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(<I18nProvider>{sidebar([session("a", { starred: true })])}</I18nProvider>);
    expect(screen.getByText("已加星號")).toBeInTheDocument();
  });

  it.each([
    ["starred", false],
    ["unstarred", true],
  ])("keeps the keyboard on the star of a conversation that is %s and so moves", (_, was) => {
    const rows = (flag: boolean) => [session("a", { starred: flag }), session("b", { starred: was })];
    const { rerender } = render(sidebar(rows(was)));
    const before = star("a");
    act(() => before.focus());
    fireEvent.click(before);

    rerender(sidebar(rows(!was)));

    expect(star("a")).not.toBe(before);
    expect(document.activeElement).toBe(star("a"));
  });

  it("keeps it there when the move empties a group", () => {
    const { rerender } = render(sidebar([session("only")]));
    act(() => star("only").focus());

    rerender(sidebar([session("only", { starred: true })]));

    expect(document.activeElement).toBe(star("only"));
  });

  it("does not pull the focus back to a star the person has left", () => {
    const { rerender } = render(sidebar([session("a")]));
    act(() => star("a").focus());
    act(() => screen.getByLabelText("Search conversations").focus());

    rerender(sidebar([session("a", { starred: true })]));

    expect(document.activeElement).toBe(screen.getByLabelText("Search conversations"));
  });

  it("moves nothing when the request failed and the row stayed", () => {
    const { rerender } = render(sidebar([session("a")]));
    const button = star("a");
    act(() => button.focus());
    fireEvent.click(button);

    rerender(sidebar([session("a")]));

    expect(star("a")).toBe(button);
    expect(document.activeElement).toBe(button);
  });

  it("does not jump to a row that left the list and came back", () => {
    const { rerender } = render(sidebar([session("a"), session("b")]));
    act(() => star("a").focus());

    rerender(sidebar([session("b")]));
    rerender(sidebar([session("a"), session("b")]));

    expect(document.activeElement).toBe(document.body);
  });
});
