import { render, screen } from "@testing-library/react";

import { UsageIndicator } from "../components/UsageIndicator";
import { I18nProvider } from "../i18n/i18n";
import { ZERO_USAGE } from "../state/chat";

describe("UsageIndicator", () => {
  it("shows the last turn and the session input/output totals", () => {
    render(
      <UsageIndicator
        usage={{
          last: { input_tokens: 10, output_tokens: 5, cached_tokens: 0, reasoning_tokens: 0 },
          total: { input_tokens: 10, output_tokens: 5, cached_tokens: 0, reasoning_tokens: 0 },
        }}
      />,
    );
    const usage = screen.getByTestId("usage");
    expect(usage).toHaveTextContent("10 in");
    expect(usage).toHaveTextContent("5 out");
  });

  it("shows cached and reasoning sub-counts only when non-zero", () => {
    render(
      <UsageIndicator
        usage={{ total: { input_tokens: 10, output_tokens: 5, cached_tokens: 3, reasoning_tokens: 2 } }}
      />,
    );
    const usage = screen.getByTestId("usage");
    expect(usage).toHaveTextContent("cached");
    expect(usage).toHaveTextContent("reasoning");
  });

  it("keeps the English wording exactly", () => {
    render(
      <UsageIndicator
        usage={{
          last: { input_tokens: 10, output_tokens: 5, cached_tokens: 0, reasoning_tokens: 0 },
          total: { input_tokens: 30, output_tokens: 15, cached_tokens: 3, reasoning_tokens: 2 },
        }}
      />,
    );

    const usage = screen.getByTestId("usage");
    expect(usage.querySelector(".usage-turn")).toHaveTextContent("turn 10 in / 5 out");
    expect(usage.querySelector(".usage-total")).toHaveTextContent(
      "conversation 30 in / 15 out / 3 cached / 2 reasoning",
    );
  });

  it("reads in Chinese without English words", () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(
      <I18nProvider>
        <UsageIndicator
          usage={{
            last: { input_tokens: 10, output_tokens: 5, cached_tokens: 0, reasoning_tokens: 0 },
            total: { input_tokens: 30, output_tokens: 15, cached_tokens: 3, reasoning_tokens: 2 },
          }}
        />
      </I18nProvider>,
    );

    const usage = screen.getByTestId("usage");
    expect(usage).toHaveTextContent("本輪 輸入 10 / 輸出 5");
    expect(usage).toHaveTextContent("整段對話 輸入 30 / 輸出 15 / 快取 3 / 推理 2");
    expect(usage.textContent).not.toMatch(/[A-Za-z]/);
    localStorage.clear();
  });

  it("renders nothing when the session total is all-zero", () => {
    const { container } = render(<UsageIndicator usage={{ total: ZERO_USAGE }} />);
    expect(container.firstChild).toBeNull();
  });

  it("shows exact authoritative cost without an estimate label", () => {
    render(
      <UsageIndicator
        usage={{ total: { input_tokens: 10, output_tokens: 5, cached_tokens: 0, reasoning_tokens: 0 } }}
        cost="0.012300"
      />,
    );
    const usage = screen.getByTestId("usage");
    expect(usage).toHaveTextContent("$0.012300");
    expect(usage).not.toHaveTextContent("est.");
  });

  it("keeps authoritative known zero visible even before token totals arrive", () => {
    render(<UsageIndicator usage={{ total: ZERO_USAGE }} cost="0" />);
    expect(screen.getByTestId("usage")).toHaveTextContent("$0");
  });
});
