import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Login } from "../components/Login";
import { I18nProvider } from "../i18n/i18n";

describe("Login", () => {
  it("submits a non-empty token", () => {
    const onSubmit = vi.fn();
    render(<Login onSubmit={onSubmit} />);

    fireEvent.change(screen.getByLabelText("access token"), {
      target: { value: "tok-alice" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(onSubmit).toHaveBeenCalledWith("tok-alice");
  });

  it("does not submit an empty token", () => {
    const onSubmit = vi.fn();
    render(<Login onSubmit={onSubmit} />);

    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("shows the hint for where the token comes from", () => {
    render(<Login onSubmit={vi.fn()} />);

    expect(screen.getByText("Paste the token your host prints at start-up.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says why a rejected token failed and what to do next", () => {
    render(<Login onSubmit={vi.fn()} rejected />);

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("This access token was not accepted.");
    expect(alert).toHaveTextContent("Paste the token your host printed at start-up, then log in again.");
    expect(screen.getByLabelText("access token")).toHaveAttribute("aria-invalid", "true");
    expect(alert).not.toHaveTextContent("Your message is kept");
  });

  it("says a typed message is kept when the token was rejected", () => {
    render(<Login onSubmit={vi.fn()} rejected messageKept />);

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Your message is kept and will be back in the message box after you log in.",
    );
  });

  describe("in zh-TW", () => {
    afterEach(() => localStorage.clear());

    it("says why and what to do next in Chinese only", () => {
      localStorage.setItem("loopplane-locale", "zh-TW");
      render(
        <I18nProvider>
          <Login onSubmit={vi.fn()} rejected />
        </I18nProvider>,
      );

      const alert = screen.getByRole("alert");
      expect(alert).toHaveTextContent("存取權杖未被接受。");
      expect(alert).toHaveTextContent("請貼上主機啟動時印出的權杖，再登入一次。");
      expect(alert.textContent).not.toMatch(/[A-Za-z]{3}/);
    });

    it("says a typed message is kept in Chinese only", () => {
      localStorage.setItem("loopplane-locale", "zh-TW");
      render(
        <I18nProvider>
          <Login onSubmit={vi.fn()} rejected messageKept />
        </I18nProvider>,
      );

      const alert = screen.getByRole("alert");
      expect(alert).toHaveTextContent("你輸入的訊息已保留，登入後會放回輸入框。");
      expect(alert.textContent).not.toMatch(/[A-Za-z]{3}/);
    });
  });
});
