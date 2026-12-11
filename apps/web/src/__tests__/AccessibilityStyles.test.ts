// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

const styles = readFileSync(
  new URL("../../../../packages/cowork-presentation/src/styles.css", import.meta.url),
  "utf8",
);

describe("accessibility style contracts", () => {
  it("preserves focus, reflow, reduced motion, and forced-color visibility", () => {
    expect(styles).not.toMatch(/input:focus\s*{[^}]*outline:\s*none/);
    expect(styles).not.toMatch(/textarea:focus\s*{[^}]*outline:\s*none/);
    expect(styles).toContain("overflow-x: clip");
    expect(styles).toContain("@media (prefers-reduced-motion: reduce)");
    expect(styles).toContain("@media (forced-colors: active)");
  });

  const block = (selector: string) => {
    const start = styles.indexOf(`${selector} {`);
    return styles.slice(start, styles.indexOf("}", start));
  };
  const token = (css: string, name: string) => {
    const value = new RegExp(`${name}: *(#[0-9a-fA-F]{6})\\b`).exec(css)?.[1];
    expect(value, `${name} is a 6-digit hex token`).toBeDefined();
    return value as string;
  };
  const luminance = (hex: string) => {
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
    const lin = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
  };
  const ratio = (a: string, b: string) => {
    const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };
  const themes = [
    ["light", block(":root")],
    ["dark", block('[data-theme="dark"]')],
  ] as const;
  // The surfaces text and marks sit on: the page, the raised panels and code blocks.
  const surfaces = ["--bg", "--bg2", "--code"];

  it("uses direction B's palette and system fonts only", () => {
    const light = block(":root");
    const dark = block('[data-theme="dark"]');
    expect(token(light, "--bg")).toBe("#ffffff");
    expect(token(light, "--accent")).toBe("#1d3bd1");
    expect(token(dark, "--bg")).toBe("#0d1024");
    expect(token(dark, "--accent")).toBe("#8196ff");
    expect(light).toMatch(/--font: *"Segoe UI", *"Microsoft JhengHei UI"/);
    expect(light).toMatch(/--mono: *"Cascadia Mono"/);
    expect(styles).not.toMatch(/@import|@font-face|url\(\s*["']?https?:/);
  });

  it("keeps body and small grey text in both themes at 4.5:1 or better on the surfaces it sits on", () => {
    for (const [name, theme] of themes) {
      for (const text of ["--ink", "--muted"]) {
        for (const surface of surfaces) {
          expect(ratio(token(theme, text), token(theme, surface)), `${name}: ${text} on ${surface}`).toBeGreaterThanOrEqual(4.5);
        }
      }
      expect(ratio(token(theme, "--accent-ink"), token(theme, "--accent")), `${name}: --accent-ink on --accent`).toBeGreaterThanOrEqual(4.5);
    }
    // The browser's own placeholder grey (#757575) is what the dark theme used to show.
    expect(styles).toMatch(/::placeholder\s*{[^}]*var\(--text-placeholder\)/);
    // A dimmed "turn" usage line fell below 4.5:1 on the raised header surface.
    expect(styles).not.toMatch(/\.usage-turn\s*{[^}]*opacity/);
  });

  it("keeps each state colour readable as text (4.5:1) and as an edge or icon (3:1) on its surfaces", () => {
    const states = ["--ok", "--err", "--warn", "--accent"];
    for (const [name, theme] of themes) {
      for (const state of states) {
        // A state's word sits on the page, a panel, a code block, or its own soft tint.
        for (const surface of [...surfaces, `${state}-soft`]) {
          expect(ratio(token(theme, state), token(theme, surface)), `${name}: ${state} text on ${surface}`).toBeGreaterThanOrEqual(4.5);
        }
      }
      for (const mark of [...states, "--edge"]) {
        for (const surface of surfaces) {
          expect(ratio(token(theme, mark), token(theme, surface)), `${name}: ${mark} edge on ${surface}`).toBeGreaterThanOrEqual(3);
        }
      }
    }
  });
});
