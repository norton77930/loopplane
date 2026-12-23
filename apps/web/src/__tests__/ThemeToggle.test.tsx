import { act, fireEvent, render, screen } from "@testing-library/react";

import { ThemeToggle } from "../components/ThemeToggle";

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

describe("ThemeToggle", () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
  });

  it("shows the theme in use and says what a press does", () => {
    osScheme(false);
    render(<ThemeToggle />);
    const button = screen.getByRole("button", { name: "toggle theme: Light" });
    expect(button).toHaveTextContent(/^Light$/);
    expect(button).toHaveAttribute("title", "Switch to dark");

    fireEvent.click(button);

    expect(screen.getByRole("button", { name: "toggle theme: Dark" })).toHaveTextContent(/^Dark$/);
    expect(button).toHaveAttribute("title", "Switch to light");
  });

  it("toggles the theme and persists the choice", () => {
    osScheme(false);
    render(<ThemeToggle />);
    const button = screen.getByLabelText(/^toggle theme/);
    expect(shown()).toBe("light");
    fireEvent.click(button);
    expect(shown()).toBe("dark");
    expect(localStorage.getItem("loopplane-theme")).toBe("dark");
  });

  it("follows the OS while no choice is stored", () => {
    const setOs = osScheme(false);
    render(<ThemeToggle />);
    expect(shown()).toBe("light");
    setOs(true);
    expect(shown()).toBe("dark");
    setOs(false);
    expect(shown()).toBe("light");
    expect(localStorage.getItem("loopplane-theme")).toBeNull();
  });

  it("keeps an explicit choice when the OS changes", () => {
    const setOs = osScheme(false);
    render(<ThemeToggle />);
    fireEvent.click(screen.getByLabelText(/^toggle theme/));
    expect(shown()).toBe("dark");
    setOs(false);
    setOs(true);
    setOs(false);
    expect(shown()).toBe("dark");
  });
});
