import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// Layout the screen captures judge, pinned in the stylesheet so a later edit does not undo it.
const styles = readFileSync("src/styles.css", "utf8");
const narrow = /@media \(max-width: 899px\) \{([\s\S]*?)\n\}/.exec(styles)?.[1] ?? "";

describe("the desktop conversation pane in a narrow window", () => {
  it("gives the context strip's line back to the transcript while the activity column is open", () => {
    expect(narrow).toMatch(/\[data-activity-open="true"\]\s+\.session-context\s*\{[^}]*display:\s*none/);
  });
});
