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

  it("keeps small grey text in both themes at 4.5:1 or better on the surfaces it sits on", () => {
    const block = (selector: string) => {
      const start = styles.indexOf(`${selector} {`);
      return styles.slice(start, styles.indexOf("}", start));
    };
    const token = (css: string, name: string) =>
      new RegExp(`${name}: *(#[0-9a-fA-F]{6})`).exec(css)?.[1] as string;
    const luminance = (hex: string) => {
      const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
      const lin = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
      return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
    };
    const ratio = (a: string, b: string) => {
      const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
      return (hi + 0.05) / (lo + 0.05);
    };

    for (const theme of [block(":root"), block('[data-theme="dark"]')]) {
      for (const text of ["--text-muted", "--text-placeholder"]) {
        for (const surface of ["--bg", "--bg-elev", "--bg-sidebar", "--bg-input"]) {
          expect(ratio(token(theme, text), token(theme, surface)), `${text} on ${surface}`).toBeGreaterThanOrEqual(4.5);
        }
      }
    }
    // The browser's own placeholder grey (#757575) is what the dark theme used to show.
    expect(styles).toMatch(/::placeholder\s*{[^}]*var\(--text-placeholder\)/);
    // A dimmed "turn" usage line fell below 4.5:1 on the raised header surface.
    expect(styles).not.toMatch(/\.usage-turn\s*{[^}]*opacity/);
  });
});
