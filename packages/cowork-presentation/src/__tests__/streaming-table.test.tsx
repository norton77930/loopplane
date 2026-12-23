import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MessageList } from "../components/MessageList";

/** What the reply draws: each table row as its cells, and all of its text. */
function draw(text: string, streaming = true) {
  const { container, unmount } = render(<MessageList entries={[{ kind: "assistant", text }]} streaming={streaming} />);
  const markdown = container.querySelector(".markdown") as HTMLElement;
  const drawn = {
    rows: [...markdown.querySelectorAll("tr")].map((row) => [...row.cells].map((cell) => cell.textContent)),
    text: markdown.textContent?.trim() ?? "",
  };
  unmount();
  return drawn;
}

const HEADER = "| File | Lines |\n";
const TABLE = `${HEADER}|---|---|\n| restore.py | 212 |\n`;

describe("a table in a reply that is still streaming", () => {
  it.each(["|", "| File", "| File | Lines |", HEADER, `${HEADER}|`, `${HEADER}|---|-`, `${HEADER}|---|---|`])(
    "draws nothing of %j until the line under the header shows it is a table",
    (cut) => {
      expect(draw(`Files:\n\n${cut}`)).toEqual({ rows: [], text: "Files:" });
    },
  );

  it("draws the header once the delimiter row is complete", () => {
    expect(draw(`${HEADER}|---|---|\n`).rows).toEqual([["File", "Lines"]]);
  });

  it.each(["|", "| bridge.py", "| bridge.py | 3", "bridge.py"])("leaves out the unfinished row %j", (cut) => {
    expect(draw(`${TABLE}${cut}`).rows).toEqual([["File", "Lines"], ["restore.py", "212"]]);
  });

  it("draws a row as soon as its line is complete", () => {
    expect(draw(`${TABLE}| bridge.py | 3 |\n`).rows).toHaveLength(3);
  });

  it("holds the same in a table without outer pipes or inside a quote", () => {
    expect(draw("File | Lines\n---|---\nbridge.py | 3").rows).toEqual([["File", "Lines"]]);
    expect(draw("File | Lines\n--").text).toBe("File | Lines");
    expect(draw("> | File | Lines |\n> |--").text).toBe("");
  });

  it("draws everything received once the reply has ended or was stopped", () => {
    expect(draw(`${TABLE}| bridge.py`, false).rows).toEqual([["File", "Lines"], ["restore.py", "212"], ["bridge.py", ""]]);
    expect(draw(HEADER, false).text).toBe("| File | Lines |");
  });

  it.each([
    ["a sentence being written", "Choose yes | no", "Choose yes | no"],
    ["a finished sentence", "Choose yes | no\n", "Choose yes | no"],
    ["inline code", "Run `ls | wc` now", "Run ls | wc now"],
    ["inline code at the start of a line", "`a | b` is a pipe", "a | b is a pipe"],
    ["a code block", "```sh\n| grep x", "| grep x"],
    ["a code block after a finished line", "```sh\n| grep x\n", "| grep x"],
    ["a line that the next one shows is no header", "| x | is the size of x.\nSo", "| x | is the size of x.\nSo"],
  ])("does not hold back %s", (_, source, shown) => {
    expect(draw(source).text).toContain(shown);
  });
});
