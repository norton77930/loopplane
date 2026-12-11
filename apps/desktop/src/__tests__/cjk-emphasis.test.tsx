import { render } from "@testing-library/react";

// The same specifier apps/desktop/src/App.tsx uses for its transcript.
import { MessageList } from "@web/components/MessageList";

describe("CJK emphasis in the desktop transcript", () => {
  it("renders **建議修法：**Windows as bold with no literal asterisks", () => {
    const { container } = render(
      <MessageList entries={[{ kind: "assistant", text: "**建議修法：**Windows 請改用 PowerShell" }]} />,
    );
    const body = container.querySelector(".markdown") as HTMLElement;
    expect(Array.from(body.querySelectorAll("strong")).map((node) => node.textContent)).toEqual(["建議修法："]);
    expect(body.textContent).not.toContain("*");
  });
});
