import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RailPrefs } from "../components/RailPrefs";

type Listener = (event: { matches: boolean }) => void;

/** A `prefers-color-scheme: dark` media query whose answer the test can flip. */
function osScheme(prefersDark: boolean) {
  const listeners = new Set<Listener>();
  const state = { dark: prefersDark };
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    get matches() {
      return query.includes("dark") && state.dark;
    },
    media: query,
    addEventListener: (_type: string, listener: Listener) => listeners.add(listener),
    removeEventListener: (_type: string, listener: Listener) => listeners.delete(listener),
  })) as unknown as typeof window.matchMedia;
  return (dark: boolean) => {
    state.dark = dark;
    act(() => listeners.forEach((listener) => listener({ matches: dark })));
  };
}

const shown = () => document.documentElement.getAttribute("data-theme");

function sidebar() {
  return render(<RailPrefs />);
}

describe("desktop theme", () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
  });

  it("starts in the OS theme and follows it while no choice is stored", () => {
    const setOs = osScheme(true);
    sidebar();
    expect(shown()).toBe("dark");
    setOs(false);
    expect(shown()).toBe("light");
    expect(screen.getByLabelText("Switch to dark theme")).toBeInTheDocument();
    expect(localStorage.getItem("loopplane-theme")).toBeNull();
  });

  it("draws the theme in use and says what a press does", () => {
    osScheme(false);
    sidebar();
    const button = screen.getByRole("button", { name: "Switch to dark theme" });
    expect(button).toHaveTextContent("☀");
    expect(button).toHaveAttribute("title", "Switch to dark theme");

    fireEvent.click(button);

    expect(screen.getByRole("button", { name: "Switch to light theme" })).toHaveTextContent("☾");
  });

  it("remembers an explicit choice and ignores later OS changes", () => {
    const setOs = osScheme(false);
    const { unmount } = sidebar();
    fireEvent.click(screen.getByLabelText("Switch to dark theme"));
    expect(shown()).toBe("dark");
    setOs(true);
    setOs(false);
    expect(shown()).toBe("dark");
    unmount();
    // A later start (the next window) reads the remembered choice, not the OS.
    document.documentElement.removeAttribute("data-theme");
    sidebar();
    expect(shown()).toBe("dark");
  });
});
