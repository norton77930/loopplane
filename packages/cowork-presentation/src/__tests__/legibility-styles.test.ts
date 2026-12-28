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

/** What a narrow window does to `selector` while something waits (#153). */
const narrowRules = [...styles.matchAll(/@media \(max-width: 899px\) \{([\s\S]*?)\n\}/g)]
  .map(([, body]) => body)
  .join("\n")
  .replace(/\/\*[\s\S]*?\*\//g, "");
const waiting = (selector: string): string =>
  [...narrowRules.matchAll(/([^{}]+)\{([^}]*)\}/g)]
    .filter(([, list]) => list!.split(",").some((one) => one.trim() === `.shell[data-attention="true"] ${selector}`))
    .map(([, , body]) => body)
    .join(";");

describe("something waiting in a narrow window", () => {
  it("keeps the column under half of the window, so the conversation is readable", () => {
    expect(waiting(".activity-column")).toMatch(/max-height:\s*min\(48dvh,\s*400px\)/);
  });

  it("leaves out the earlier tools, the touched files, the cost foot and the composer's options", () => {
    for (const selector of [".tool-run", ".activity-body > .timeline", ".files-touched", ".inspection-foot", ".composer-extras"]) {
      expect(waiting(selector), selector).toMatch(/display:\s*none/);
    }
  });

  it("gives up the change before anything else, down to three of its lines", () => {
    expect(waiting(".activity-column .dock-diff")).toMatch(/flex:\s*0 \d+ auto/);
    expect(waiting(".activity-column .dock-diff")).toMatch(/min-height:\s*58px/);
  });

  it("never shrinks the buttons or lets them scroll out of the block", () => {
    expect(waiting(".activity-column .dock-actions")).toMatch(/flex:\s*none/);
    expect(waiting(".activity-column .dock-actions")).toMatch(/position:\s*sticky/);
    expect(waiting(".activity-column .dock-body")).toMatch(/overflow-y:\s*auto/);
  });

  it("lets a long question scroll in its own place", () => {
    expect(waiting(".activity-column .dock-prompt")).toMatch(/overflow-y:\s*auto/);
  });

  // Shrinking them in step leaves the choices a fraction of a pixel short, which draws a scrollbar.
  it("takes the room from a long question, and next to none of it from the choices", () => {
    const shrink = (selector: string) => Number(/flex:\s*0 (\d+) auto/.exec(waiting(selector))?.[1]);
    expect(shrink(".activity-column .dock-prompt") / shrink(".activity-column .dock-options")).toBeGreaterThanOrEqual(100000);
  });

  it("uses smaller words for the run's state in English, so its head stays one line", () => {
    expect(waiting(".run-state-word:lang(en)")).toMatch(/font-size:\s*14px/);
  });

  it("gives the conversation room from around the message", () => {
    expect(waiting(".jump-strip")).toMatch(/height:\s*24px/);
    expect(waiting(".message-user .bubble")).toMatch(/padding-block:\s*7px/);
  });

  it("shortens a long file path from its start in a short window, so the file name stays", () => {
    const short = /@media \(max-width: 899px\) and \(max-height: 720px\) \{([\s\S]*?)\n\}/.exec(styles)?.[1] ?? "";
    const path = /\.dock-path-text\s*\{([^}]*)\}/.exec(short)?.[1] ?? "";
    expect(path).toMatch(/white-space:\s*nowrap/);
    expect(path).toMatch(/text-overflow:\s*ellipsis/);
    expect(path).toMatch(/direction:\s*rtl/);
    // Cut, it is a button: big enough to touch, and open it wraps.
    expect(/\.dock-path\s*\{([^}]*)\}/.exec(short)?.[1] ?? "").toMatch(/min-height:\s*24px/);
    expect(/\[aria-expanded="true"\] \.dock-path-text\s*\{([^}]*)\}/.exec(short)?.[1] ?? "").toMatch(/white-space:\s*normal/);
  });
});

describe("the web's Activity button in a narrow window", () => {
  it("is set off from the transcript under it, so a line cut at the edge does not look covered", () => {
    const at = (selector: string) => new RegExp(`\\n  ${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")} \\{([^}]*)\\}`).exec(narrow)?.[1] ?? "";

    expect(at(".chat-column > .activity-toggle")).toMatch(/margin-bottom:\s*[1-9]\d*px/);
    expect(at(".chat-column > .activity-toggle + .chat-content")).toMatch(/border-top:\s*1px solid var\(--border\)/);
  });
});
