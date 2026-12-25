import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { Composer } from "../components/Composer";
import { I18nProvider } from "../i18n/i18n";

describe("Composer", () => {
  it("integrates supporting controls and prompt into one input surface", () => {
    const { container } = render(
      <Composer
        disabled={false}
        onSend={() => undefined}
        extras={<span data-testid="composer-control">Model and attachments</span>}
      />,
    );

    const surface = container.querySelector(".composer-surface");
    expect(surface).toContainElement(screen.getByTestId("composer-control"));
    expect(surface).toContainElement(screen.getByLabelText("prompt"));
  });

  it("disables the input and Send while a run is in flight", () => {
    render(<Composer disabled onSend={() => undefined} />);
    expect(screen.getByLabelText("prompt")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("offers Stop in place of Send while a run is going, and Send again after", () => {
    const onStop = vi.fn();
    const { rerender } = render(<Composer disabled running onStop={onStop} onSend={() => undefined} />);

    expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
    const stop = screen.getByRole("button", { name: "Stop" });
    expect(stop).toBeEnabled();
    expect(stop).toHaveAttribute("type", "button");
    expect(stop).toHaveTextContent("Stop");
    fireEvent.click(stop);
    expect(onStop).toHaveBeenCalledTimes(1);

    rerender(<Composer disabled={false} onSend={() => undefined} />);
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
  });

  it("emits trimmed, non-empty text and clears the field", () => {
    const onSend = vi.fn();
    render(<Composer disabled={false} onSend={onSend} />);
    const input = screen.getByLabelText("prompt") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "  hello  " } });
    fireEvent.submit(input.closest("form")!);
    expect(onSend).toHaveBeenCalledWith("hello");
    expect(input.value).toBe("");
  });

  it("ignores an empty or whitespace-only prompt", () => {
    const onSend = vi.fn();
    render(<Composer disabled={false} onSend={onSend} />);
    const input = screen.getByLabelText("prompt");
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.submit(input.closest("form")!);
    expect(onSend).not.toHaveBeenCalled();
  });

  it("keeps editing available but blocks submit while supporting work is pending", () => {
    const onSend = vi.fn();
    render(<Composer disabled={false} sendDisabled onSend={onSend} />);
    const input = screen.getByLabelText("prompt");

    fireEvent.change(input, { target: { value: "wait for upload" } });
    expect(input).not.toBeDisabled();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    fireEvent.submit(input.closest("form")!);
    expect(onSend).not.toHaveBeenCalled();
  });

  it("says what a message does here, in the box and on top of it, also while one types", () => {
    const { rerender, container } = render(
      <Composer disabled={false} onSend={() => undefined} placeholder="Write to go on…" note="It goes on here." />,
    );
    const input = screen.getByLabelText("prompt");
    expect(input).toHaveAttribute("placeholder", "Write to go on…");
    expect(input).toHaveAccessibleDescription("It goes on here.");

    fireEvent.change(input, { target: { value: "and now" } });
    expect(container.querySelector(".composer-surface")).toContainElement(screen.getByText("It goes on here."));

    rerender(<Composer disabled={false} onSend={() => undefined} />);
    expect(input).toHaveAttribute("placeholder", "Message LoopPlane...");
    expect(input).not.toHaveAccessibleDescription();
    expect(screen.queryByText("It goes on here.")).toBeNull();
  });

  it("is as tall as a text that comes from outside, also when that came while the box was away", () => {
    let hidden = false;
    // jsdom has no layout: 20px a line, and nothing while the box is not drawn.
    const layout = { configurable: true, get(this: HTMLTextAreaElement) { return hidden ? 0 : 20 * this.value.split("\n").length; } };
    const composer = (value: string) => <Composer disabled={false} onSend={() => undefined} value={value} hidden={hidden} />;
    const { rerender } = render(composer("one"));
    const input = screen.getByLabelText("prompt");
    Object.defineProperty(input, "scrollHeight", layout);

    rerender(composer("one\ntwo\nthree"));
    expect(input.style.height).toBe("60px");

    hidden = true;
    rerender(composer("one\ntwo\nthree\nfour"));
    hidden = false;
    rerender(composer("one\ntwo\nthree\nfour"));
    expect(input.style.height).toBe("80px");
  });

  it("takes the focus when it is told to, and not only because it appears", () => {
    const { rerender } = render(<Composer disabled={false} onSend={() => undefined} />);
    expect(screen.getByLabelText("prompt")).not.toHaveFocus();
    rerender(<Composer disabled={false} onSend={() => undefined} focusToken={1} />);
    expect(screen.getByLabelText("prompt")).toHaveFocus();
  });

  describe("a message that is a slash command", () => {
    const COMMANDS = [{ id: "toggle-inspect", label: "Toggle inspection panel" }];

    function typeAndSubmit(text: string) {
      const onSend = vi.fn();
      const onCommand = vi.fn();
      render(<Composer disabled={false} onSend={onSend} onCommand={onCommand} commands={COMMANDS} />);
      const input = screen.getByLabelText("prompt") as HTMLTextAreaElement;
      fireEvent.change(input, { target: { value: text } });
      fireEvent.submit(input.closest("form")!);
      return { onSend, onCommand, input };
    }

    it("runs a command the web app can do instead of sending it", () => {
      const { onSend, onCommand, input } = typeAndSubmit("/insp");
      expect(onSend).not.toHaveBeenCalled();
      expect(onCommand).toHaveBeenCalledWith("toggle-inspect");
      expect(input.value).toBe("");
    });

    it("never sends a command the web app does not have, says so, and keeps the text", () => {
      for (const text of ["/compact", "/memory"]) {
        const { onSend, onCommand, input } = typeAndSubmit(text);
        expect(onSend).not.toHaveBeenCalled();
        expect(onCommand).not.toHaveBeenCalled();
        expect(input.value).toBe(text);
        expect(screen.getByRole("status")).toHaveTextContent(`${text} is not available on the web app`);
        cleanup();
      }
    });

    it("drops the notice once the text is edited", () => {
      const { input } = typeAndSubmit("/compact");
      expect(screen.getByRole("status")).toBeInTheDocument();
      fireEvent.change(input, { target: { value: "/compac" } });
      expect(screen.queryByRole("status")).toBeNull();
    });

    it("says so in Chinese in zh-TW", () => {
      localStorage.setItem("loopplane-locale", "zh-TW");
      const onSend = vi.fn();
      render(
        <I18nProvider>
          <Composer disabled={false} onSend={onSend} commands={COMMANDS} />
        </I18nProvider>,
      );
      const input = screen.getByLabelText("輸入訊息");
      fireEvent.change(input, { target: { value: "/memory" } });
      fireEvent.submit(input.closest("form")!);
      expect(onSend).not.toHaveBeenCalled();
      expect(screen.getByRole("status")).toHaveTextContent("/memory 在網頁版無法使用");
      localStorage.clear();
    });

    it("still sends text that only starts with a slash: a path, or a slash with a sentence", () => {
      for (const text of ["/usr/bin is where it lives", "/usr/bin", "/ what is this", "see /compact"]) {
        const { onSend } = typeAndSubmit(text);
        expect(onSend, text).toHaveBeenCalledWith(text);
        cleanup();
      }
    });
  });
});
