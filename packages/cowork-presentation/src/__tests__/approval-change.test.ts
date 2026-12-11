import { describe, expect, it } from "vitest";

import { describeChange } from "../approvalChange";
import { MAX_VALUE_CHARS } from "../toolInput";

describe("describeChange: the file and the change an approval asks about", () => {
  it("reads an edit as the removed lines then the added lines", () => {
    expect(
      describeChange({ path: "src/a.py", old_string: "x = 1\ny = 2", new_string: "x = 3" }),
    ).toEqual({
      path: "src/a.py",
      lines: [
        { kind: "remove", text: "x = 1" },
        { kind: "remove", text: "y = 2" },
        { kind: "add", text: "x = 3" },
      ],
      added: 1,
      removed: 2,
    });
  });

  it("reads a write as a file of added lines, ignoring the newline that ends it", () => {
    expect(describeChange({ path: "notes.md", content: "one\ntwo\n" })).toEqual({
      path: "notes.md",
      lines: [
        { kind: "add", text: "one" },
        { kind: "add", text: "two" },
      ],
      added: 2,
      removed: 0,
    });
  });

  it("keeps blank lines inside the change and treats an empty side as no lines", () => {
    const change = describeChange({ path: "a", old_string: "", new_string: "a\n\nb" });
    expect(change?.lines.map((line) => line.text)).toEqual(["a", "", "b"]);
    expect(change?.removed).toBe(0);
  });

  it("reads the same fields from the runtime's one-line summary and from JSON text", () => {
    expect(describeChange("path='a.py', content='hello'")?.lines).toEqual([{ kind: "add", text: "hello" }]);
    expect(describeChange('{"path": "a.py", "content": "hi"}')?.path).toBe("a.py");
  });

  it("says nothing for a tool whose input is not a file change", () => {
    expect(describeChange({ command: "ls" })).toBeNull();
    expect(describeChange({ path: "a.py" })).toBeNull();
    expect(describeChange("just words")).toBeNull();
    expect(describeChange(undefined)).toBeNull();
  });

  it("declines a change too large to show whole, so the listing can say what was left out", () => {
    expect(describeChange({ path: "a", content: "q".repeat(MAX_VALUE_CHARS + 1) })).toBeNull();
  });
});
