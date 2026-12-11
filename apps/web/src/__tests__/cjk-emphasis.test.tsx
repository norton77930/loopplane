import { render } from "@testing-library/react";

import { MessageList } from "../components/MessageList";

describe("CJK emphasis in the web transcript", () => {
  it("renders **建議修法:**Windows as bold with no literal asterisks", () => {
    const { container } = render(
      <MessageList entries={[{ kind: "assistant", text: "**建議修法:**Windows 請改用 PowerShell" }]} />,
    );
    const body = container.querySelector(".markdown") as HTMLElement;
    expect(Array.from(body.querySelectorAll("strong")).map((node) => node.textContent)).toEqual(["建議修法:"]);
    expect(body.textContent).not.toContain("*");
  });
});
