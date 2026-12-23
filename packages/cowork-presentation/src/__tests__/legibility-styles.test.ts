import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// Layout the screen captures judge, pinned in the stylesheet so a later edit does not undo them.
const styles = readFileSync("src/styles.css", "utf8");
const rule = (selector: string): string =>
  new RegExp(`${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{([^}]*)\\}`).exec(styles)?.[1] ?? "";
const narrow = /@media \(max-width: 899px\) \{([\s\S]*?)\n\}/.exec(styles)?.[1] ?? "";

describe("a conversation row", () => {
  it("lets its state word wrap rather than end in an ellipsis, so the word is always readable", () => {
    expect(rule(".conversation-meta")).toMatch(/flex-wrap:\s*wrap/);
    expect(rule(".conversation-state")).not.toMatch(/text-overflow:\s*ellipsis/);
  });

  it("keeps the folder chip whole", () => {
    expect(rule(".folder-label")).toMatch(/flex:\s*none/);
  });
});

describe("a folder row", () => {
  it("is one line: name, status and the Remove link side by side, so the list above keeps its room", () => {
    const tracks = /grid-template-columns:\s*([^;]*);/.exec(rule(".folder-row"))?.[1] ?? "";

    expect(tracks.trim().split(/\s+(?![^()]*\))/)).toHaveLength(3);
    expect(rule(".folder-actions")).toMatch(/grid-column:\s*3\b/);
  });
});

describe("the conversation panel", () => {
  it("shares its height out so the folder block and the list stay inside the window", () => {
    const nav = rule(".conversation-nav");

    expect(nav).toMatch(/display:\s*flex/);
    expect(nav).toMatch(/flex-direction:\s*column/);
    expect(nav).toMatch(/min-height:\s*0/);
  });
});

describe("a control that is off while a run goes", () => {
  it("keeps the folder block and the new-conversation button as legible as when they are on", () => {
    expect(rule(".folder-block button:disabled")).toMatch(/opacity:\s*1\b/);
    expect(rule(".panel-new:disabled")).toMatch(/opacity:\s*1\b/);
  });
});

describe("an ended conversation", () => {
  it("keeps the text that informs at full strength, and the dashed border", () => {
    expect(rule('.composer-surface[data-unavailable="true"] textarea::placeholder')).not.toMatch(/opacity:\s*0?\./);
    expect(rule(".follow-up-select:disabled")).toMatch(/opacity:\s*1\b/);
    expect(rule('.composer-surface[data-unavailable="true"]')).toMatch(/border-style:\s*dashed/);
  });
});

describe("the folded activity column", () => {
  it("leaves the conversation more than half of a short window", () => {
    const height = /\.activity-column \{[^}]*max-height:\s*min\((\d+)dvh,/.exec(narrow)?.[1];

    expect(Number(height)).toBeGreaterThan(0);
    expect(Number(height)).toBeLessThanOrEqual(40);
  });

  it("shows the run state and its model on one line, so the column's head stays short", () => {
    expect(narrow).toMatch(/\.run-state-model\s*\{[^}]*flex-basis:\s*auto/);
  });
});
