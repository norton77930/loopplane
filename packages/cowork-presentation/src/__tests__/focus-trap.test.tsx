import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useFocusTrap } from "../hooks/useFocusTrap";
import { pressTab } from "./tab-order";

type Options = Parameters<typeof useFocusTrap>[3];

function Harness({ onClose, options }: { onClose: () => void; options?: Options }) {
  const ref = useFocusTrap<HTMLDivElement>(onClose, true, true, options);
  return (
    <>
      <button type="button">Before</button>
      <div ref={ref} role="dialog" aria-label="Trapped">
        <button type="button">One</button>
        {/* Focused by React at commit, before the hook's effect runs. */}
        <button type="button" autoFocus>
          Two
        </button>
        <button type="button">Three</button>
      </div>
      <button type="button">After</button>
    </>
  );
}

const inside = () => screen.getByRole("dialog").contains(document.activeElement);
const active = () => (document.activeElement as HTMLElement).textContent;

describe("useFocusTrap defaults", () => {
  it("moves focus to the first control, closes on Escape, and wraps Tab", () => {
    const onClose = vi.fn();
    render(<Harness onClose={onClose} />);

    expect(active()).toBe("One");
    const escape = fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(escape).toBe(false);

    screen.getByRole("button", { name: "Three" }).focus();
    pressTab();
    expect(active()).toBe("One");
    pressTab(true);
    expect(active()).toBe("Three");
  });
});

describe("useFocusTrap with the caller keeping Escape and first focus (096)", () => {
  const options = { handleEscape: false, moveFocusOnOpen: false } as Options;

  it("does not move the first focus", () => {
    render(<Harness onClose={vi.fn()} options={options} />);

    expect(active()).toBe("Two");
  });

  it("does not handle Escape", () => {
    const onClose = vi.fn();
    render(<Harness onClose={onClose} options={options} />);

    const proceed = fireEvent.keyDown(document.activeElement!, { key: "Escape" });

    expect(onClose).not.toHaveBeenCalled();
    expect(proceed).toBe(true);
  });

  it("still wraps Tab and Shift+Tab: twenty presses each way stay inside", () => {
    render(<Harness onClose={vi.fn()} options={options} />);

    for (let press = 0; press < 20; press += 1) {
      pressTab();
      expect(inside()).toBe(true);
    }
    for (let press = 0; press < 20; press += 1) {
      pressTab(true);
      expect(inside()).toBe(true);
    }
  });

  it("wraps from the last control to the first and back", () => {
    render(<Harness onClose={vi.fn()} options={options} />);

    screen.getByRole("button", { name: "Three" }).focus();
    pressTab();
    expect(active()).toBe("One");
    pressTab(true);
    expect(active()).toBe("Three");
  });
});
