import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MessageList } from "../components/MessageList";

function assistantBody(text: string): HTMLElement {
  const { container } = render(<MessageList entries={[{ kind: "assistant", text }]} />);
  return container.querySelector(".markdown") as HTMLElement;
}

function strongs(body: HTMLElement): string[] {
  return Array.from(body.querySelectorAll("strong")).map((node) => node.textContent ?? "");
}

describe("CJK emphasis in assistant markdown", () => {
  it("bolds a closing ** that follows punctuation and precedes a letter", () => {
    const body = assistantBody("**建議修法:**Windows 請改用 PowerShell");
    expect(strongs(body)).toEqual(["建議修法:"]);
    expect(body.textContent).not.toContain("*");
    expect(body.textContent).toBe("建議修法:Windows 請改用 PowerShell");
  });

  it("bolds the full-width colon form", () => {
    const body = assistantBody("**建議修法：**Windows");
    expect(strongs(body)).toEqual(["建議修法："]);
    expect(body.textContent).not.toContain("*");
  });

  it("bolds a quoted phrase followed by CJK text", () => {
    const body = assistantBody("請看 **「重要」**事項，以及 **粗體:**文字");
    expect(strongs(body)).toEqual(["「重要」", "粗體:"]);
    expect(body.textContent).not.toContain("*");
  });

  it("keeps emphasis that already works", () => {
    const body = assistantBody("**注意**，這裡要小心");
    expect(strongs(body)).toEqual(["注意"]);
    expect(body.textContent).not.toContain("*");
  });

  it("bolds across an inline code span", () => {
    const body = assistantBody("**執行 `npm ci`:**然後重試");
    expect(strongs(body)).toEqual(["執行 npm ci:"]);
    expect(body.querySelector("strong code")?.textContent).toBe("npm ci");
    expect(body.textContent).not.toContain("*");
  });

  it("leaves English emphasis as it was", () => {
    const body = assistantBody("**Note:** this is **bold** text, and **fix:**Windows stays literal");
    expect(strongs(body)).toEqual(["Note:", "bold"]);
    expect(body.textContent).toContain("**fix:**Windows");
  });

  it("keeps asterisks in inline code and fenced blocks", () => {
    const body = assistantBody("用 `**建議:**Windows` 表示\n\n```\n**建議:**Windows\n```");
    expect(body.querySelectorAll("strong")).toHaveLength(0);
    const codes = Array.from(body.querySelectorAll("code")).map((node) => node.textContent);
    expect(codes[0]).toBe("**建議:**Windows");
    expect(codes[1]).toContain("**建議:**Windows");
  });

  it("does not break ** inside a URL", () => {
    const body = assistantBody("見 https://example.com/a**b**c 與 [連結](https://example.com/x**y**z)文字");
    const links = Array.from(body.querySelectorAll("a")).map((node) => node.getAttribute("href"));
    expect(links).toContain("https://example.com/x**y**z");
    expect(body.querySelectorAll("strong")).toHaveLength(0);
  });

  it("leaves an unbalanced or dangling ** literal (streaming)", () => {
    expect(strongs(assistantBody("**建議修法"))).toEqual([]);
    expect(assistantBody("**建議修法").textContent).toBe("**建議修法");
    expect(assistantBody("先寫 **建議修法:").textContent).toBe("先寫 **建議修法:");
  });

  it("does not turn spaced ** into emphasis", () => {
    const body = assistantBody("2 ** 3 ** 4 是冪運算");
    expect(body.querySelectorAll("strong")).toHaveLength(0);
    expect(body.textContent).toContain("2 ** 3 ** 4");
  });

  it("keeps an escaped ** literal", () => {
    const body = assistantBody("\\*\\*建議:\\*\\*Windows");
    expect(body.querySelectorAll("strong")).toHaveLength(0);
    expect(body.textContent).toBe("**建議:**Windows");
  });
});
