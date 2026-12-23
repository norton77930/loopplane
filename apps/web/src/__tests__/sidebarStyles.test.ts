// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

// The web's own stylesheet: the desktop sidebar uses the same class names and must not get these.
const styles = readFileSync(new URL("../styles.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

const rule = (selector: string) =>
  [...styles.matchAll(/([^{}]+)\{([^}]*)\}/g)]
    .filter((match) => match[1].trim().split(/\s*,\s*/).includes(selector))
    .map((match) => match[2])
    .join("\n");

describe("web conversation rows", () => {
  it("gives a title two lines, then an ellipsis", () => {
    const title = rule(".conversation-title");
    expect(title).toMatch(/white-space:\s*normal/);
    expect(title).toMatch(/-webkit-line-clamp:\s*2/);
    expect(title).toMatch(/overflow-wrap:\s*anywhere/);
  });

  it("keeps the room of the three actions free on the last line", () => {
    const actions = rule(".conversation-actions");
    expect(actions).toMatch(/top:\s*auto/);
    expect(actions).toMatch(/background:\s*none/);
    // Three 24px controls, 6px from the row's edge, past the row's own 9px of border and padding.
    expect(Number(/padding:\s*[\d.]+px (\d+)px/.exec(rule(".conversation-meta"))?.[1])).toBeGreaterThanOrEqual(72);
    for (const control of ["> button", ".session-menu > button", ".session-select"]) {
      expect(rule(`.conversation-actions ${control}`), control).toMatch(/width:\s*24px[^}]*height:\s*24px/);
    }
  });
});
