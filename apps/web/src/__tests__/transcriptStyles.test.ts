// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

const styles = readFileSync(
  new URL("../../../../packages/cowork-presentation/src/styles.css", import.meta.url),
  "utf8",
);

describe("transcript layout contracts", () => {
  it("keeps every transcript entry at its natural height so the transcript scrolls instead", () => {
    // `.messages` is a flex column. An entry with `overflow: hidden` (the tool row) has an
    // automatic minimum height of 0, so with the default `flex-shrink: 1` it was squashed —
    // or collapsed to nothing — whenever the conversation was taller than the scroll box.
    expect(styles).toMatch(/\.messages\s*>\s*\*\s*{[^}]*flex-shrink:\s*0/);
  });

  it("bounds an opened tool row's input and result in a box that scrolls", () => {
    expect(styles).toMatch(/\.tool-card \.tool-io-rows, \.tool-card \.tool-io-value\s*{[^}]*max-height:[^;]+;[^}]*overflow:\s*auto/);
  });

  it("shows a scroll cue on each height-capped input block, with no JavaScript and no size change", () => {
    // Scroll shadows: cover layers (the block's own colour, `local`) hide shadow layers (`scroll`)
    // at the ends, so a shadow shows only on a side that still has content.
    const rulesFor = (selector: string) =>
      [...styles.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^}]*)\}/g)]
        .filter((match) => match[1].trim().split(/\s*,\s*/).includes(selector))
        .map((match) => match[2])
        .join("\n");
    for (const selector of [".cowork-approval-input", ".tool-card .tool-io-rows", ".tool-card .tool-io-value"]) {
      const rules = rulesFor(selector);
      expect(rules, selector).toMatch(/background-attachment:\s*local,\s*local,\s*scroll,\s*scroll/);
      expect(rules, selector).toMatch(/background-image:[^;]*linear-gradient[^;]*radial-gradient/);
    }
    // Colours come from tokens only, so the cue follows the theme.
    const cue = rulesFor(".cowork-approval-input") + rulesFor(".tool-card .tool-io-rows");
    expect(cue).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(/i);
  });

  it("stacks an error ending at narrow widths: no stray rules, Retry on its own line under the box", () => {
    const narrow = /@media \(max-width: 40rem\)\s*{([\s\S]*?)\n}/g;
    const blocks = [...styles.matchAll(narrow)].map((match) => match[1]).join("\n");
    expect(blocks).toMatch(/\.terminated-marker\.run-failed::before,\s*\.terminated-marker\.run-failed::after\s*{[^}]*display:\s*none/);
    expect(blocks).toMatch(/\.terminated-marker\.run-failed\s*{[^}]*flex-direction:\s*column/);
  });
});

describe("approval question", () => {
  it("sets the tool name close to the question mark, so it does not read as a space", () => {
    const rule = /\.cowork-approval-question code\s*{([^}]*)}/.exec(styles)?.[1] ?? "";
    const padding = /padding:\s*([^;]+);/.exec(rule)?.[1].trim().split(/\s+/) ?? [];
    // padding: <vertical> <horizontal> (or four values, right second).
    const right = Number.parseFloat(padding[1] ?? padding[0] ?? "0");
    expect(right).toBeLessThanOrEqual(2);
  });
});

describe("rename input in a conversation row", () => {
  const rule = /\.session-rename\s*{([^}]*)}/.exec(styles)?.[1] ?? "";

  it("fills the width left by the checkbox", () => {
    expect(rule).toMatch(/flex:\s*1 1 auto/);
    expect(rule).toMatch(/width:\s*100%/);
    expect(rule).toMatch(/min-width:\s*0/);
  });

  it("is as tall as the title button it replaces, so the rows below do not move", () => {
    // Title button: 1px border + 6px padding + one 1.55 line, set in the body font.
    expect(rule).toMatch(/font:\s*inherit/);
    expect(rule).toMatch(/box-sizing:\s*border-box/);
    expect(rule).toMatch(/height:\s*calc\(1\.55em \+ 14px\)/);
  });
});
