import { act, render, screen } from "@testing-library/react";

import { I18nProvider, useTranslation } from "../i18n/i18n";

let switchTo: ((locale: "en" | "zh-TW") => void) | undefined;

function Probe({ id }: { id: string }) {
  const { t, setLocale } = useTranslation();
  if (id === "wrapped-a") switchTo = setLocale;
  return <span data-testid={id}>{t("empty.title")}</span>;
}

describe("web I18nProvider nesting", () => {
  beforeEach(() => localStorage.clear());

  it("switches every wrapped consumer and the root together", () => {
    // Mirrors main.tsx: a root provider, with each web component wrapping its own.
    render(
      <I18nProvider>
        <Probe id="root" />
        <I18nProvider>
          <Probe id="wrapped-a" />
        </I18nProvider>
        <I18nProvider>
          <Probe id="wrapped-b" />
        </I18nProvider>
      </I18nProvider>,
    );
    const before = screen.getByTestId("root").textContent;
    expect(screen.getByTestId("wrapped-b").textContent).toBe(before);

    act(() => switchTo?.("zh-TW"));

    const after = screen.getByTestId("root").textContent;
    expect(after).not.toBe(before);
    expect(screen.getByTestId("wrapped-a").textContent).toBe(after);
    expect(screen.getByTestId("wrapped-b").textContent).toBe(after);
    expect(localStorage.getItem("loopplane-locale")).toBe("zh-TW");

    act(() => switchTo?.("en"));
    expect(screen.getByTestId("root").textContent).toBe(before);
    expect(screen.getByTestId("wrapped-b").textContent).toBe(before);
  });
});
