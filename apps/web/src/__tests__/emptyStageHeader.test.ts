// @ts-ignore Vitest provides Node built-ins at runtime; the Web tsconfig intentionally omits Node types.
import { readFileSync } from "node:fs";

const webStyles = readFileSync(new URL("../styles.css", import.meta.url), "utf8");

describe("empty chat stage keeps the header row at the top", () => {
  it("centres only the greeting and composer, not the header with its Inspect toggle", () => {
    // The column centres its children on the main axis; auto margins take the free space first,
    // so the header stays on top and the rest is centred in what is left, at every width.
    expect(webStyles).toMatch(/\.shell\[data-chat-stage="empty"\] \.chat-header\s*{[^}]*margin-bottom:\s*auto/);
    expect(webStyles).toMatch(/\.shell\[data-chat-stage="empty"\] \.composer-slot\s*{[^}]*margin-bottom:\s*auto/);
  });
});
