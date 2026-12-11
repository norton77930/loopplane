import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MessageList } from "../components/MessageList";
import { PresentationI18nProvider } from "../i18n/i18n";

describe("MessageList empty state", () => {
  it("says what to do next in one calm line, with nothing to pick from", () => {
    render(<MessageList entries={[]} />);

    expect(screen.getByRole("heading", { name: "Start a conversation" })).toBeInTheDocument();
    expect(screen.getByText("Ask a question, or tell me what you want done.")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("lets a host word that line for what it can do", () => {
    render(<MessageList entries={[]} emptyHint="Ask about loopplane, or anything else." />);

    expect(screen.getByText("Ask about loopplane, or anything else.")).toBeInTheDocument();
    expect(screen.queryByText("Ask a question, or tell me what you want done.")).not.toBeInTheDocument();
  });

  it("draws what a host adds under the line, such as the desktop's missing folder", () => {
    render(<MessageList entries={[]} emptyNotice={<button type="button">Bind a folder</button>} />);

    expect(screen.getByRole("button", { name: "Bind a folder" })).toBeInTheDocument();
  });

  it("reads in zh-TW with no English left", () => {
    render(
      <PresentationI18nProvider messages={{ en: {}, "zh-TW": {} }} defaultLocale="zh-TW">
        <MessageList entries={[]} />
      </PresentationI18nProvider>,
    );

    const state = document.querySelector(".empty-state")!;
    expect(state).toHaveTextContent("開始一段對話");
    expect(state).toHaveTextContent("直接發問,或告訴我你想完成什麼。");
    expect(state.textContent).not.toMatch(/[A-Za-z]/);
  });
});
