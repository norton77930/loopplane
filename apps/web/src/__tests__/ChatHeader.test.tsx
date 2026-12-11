import { fireEvent, render, screen } from "@testing-library/react";

import { ChatHeader } from "../components/ChatHeader";
import { I18nProvider } from "../i18n/i18n";
import { ZERO_USAGE } from "../state/chat";

const noop = () => undefined;

describe("ChatHeader", () => {
  beforeEach(() => {
    // ThemeToggle (embedded) reads matchMedia on init.
    window.matchMedia = vi.fn().mockReturnValue({
      matches: false,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }) as unknown as typeof window.matchMedia;
  });

  it("shows the run status label", () => {
    render(
      <ChatHeader
        status="running"
        usage={{ total: ZERO_USAGE }}
        inspectOpen={false}
        onToggleInspect={noop}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Running");
    expect(screen.getByRole("status")).toHaveAttribute("aria-live", "polite");
    expect(screen.getByRole("status")).toHaveAttribute("aria-atomic", "true");
  });

  it("names the open conversation, and a new one says so", () => {
    const { rerender } = render(
      <ChatHeader
        status="idle"
        usage={{ total: ZERO_USAGE }}
        inspectOpen={false}
        onToggleInspect={noop}
        title="Fix the login redirect"
      />,
    );
    expect(screen.getByRole("heading", { level: 1, name: "Fix the login redirect" })).toBeInTheDocument();

    rerender(
      <ChatHeader
        status="idle"
        usage={{ total: ZERO_USAGE }}
        inspectOpen={false}
        onToggleInspect={noop}
      />,
    );
    expect(screen.getByRole("heading", { level: 1, name: "New conversation" })).toBeInTheDocument();
  });

  it("leaves Stop to the composer, where it takes the place of Send", () => {
    render(<ChatHeader status="running" usage={{ total: ZERO_USAGE }} inspectOpen={false} onToggleInspect={noop} />);

    expect(screen.queryByText("Stop")).not.toBeInTheDocument();
  });

  it("words the model and context captions in the chosen language", () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(
      <I18nProvider>
        <ChatHeader
          status="idle"
          usage={{ total: ZERO_USAGE }}
          inspectOpen={false}
          onToggleInspect={noop}
          modelName="claude-opus"
          contextName="Docs"
        />
      </I18nProvider>,
    );

    expect(screen.getByText("目前模型: claude-opus")).toBeInTheDocument();
    expect(screen.getByText("情境: Docs")).toBeInTheDocument();
    localStorage.clear();
  });

  it("toggles the inspection panel", () => {
    const onToggleInspect = vi.fn();
    render(
      <ChatHeader
        status="idle"
        usage={{ total: ZERO_USAGE }}
        inspectOpen={false}
        onToggleInspect={onToggleInspect}
      />,
    );
    fireEvent.click(screen.getByText("Inspect"));
    expect(onToggleInspect).toHaveBeenCalled();
  });
});
