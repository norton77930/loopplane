import { act, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PresentationI18nProvider, useTranslation } from "../i18n/i18n";

const MESSAGES = {
  en: { greet: "Hello" },
  "zh-TW": { greet: "你好" },
};

let switchTo: ((locale: string) => void) | undefined;

function Probe({ id }: { id: string }) {
  const { t, setLocale } = useTranslation();
  if (id === "inner-a") switchTo = setLocale;
  return <span data-testid={id}>{t("greet")}</span>;
}

describe("PresentationI18nProvider inherit", () => {
  it("shares one locale with every nested inherit provider", () => {
    render(
      <PresentationI18nProvider messages={MESSAGES}>
        <Probe id="outer" />
        <PresentationI18nProvider messages={MESSAGES} inherit>
          <Probe id="inner-a" />
        </PresentationI18nProvider>
        <PresentationI18nProvider messages={MESSAGES} inherit>
          <Probe id="inner-b" />
        </PresentationI18nProvider>
      </PresentationI18nProvider>,
    );
    expect(screen.getByTestId("outer")).toHaveTextContent("Hello");

    act(() => switchTo?.("zh-TW"));

    expect(screen.getByTestId("outer")).toHaveTextContent("你好");
    expect(screen.getByTestId("inner-a")).toHaveTextContent("你好");
    expect(screen.getByTestId("inner-b")).toHaveTextContent("你好");
    expect(document.documentElement.lang).toBe("zh-TW");
  });

  it("keeps nested providers isolated without inherit", () => {
    render(
      <PresentationI18nProvider messages={MESSAGES}>
        <Probe id="outer" />
        <PresentationI18nProvider messages={MESSAGES}>
          <Probe id="inner-a" />
        </PresentationI18nProvider>
        <PresentationI18nProvider messages={MESSAGES}>
          <Probe id="inner-b" />
        </PresentationI18nProvider>
      </PresentationI18nProvider>,
    );

    act(() => switchTo?.("zh-TW"));

    expect(screen.getByTestId("inner-a")).toHaveTextContent("你好");
    expect(screen.getByTestId("outer")).toHaveTextContent("Hello");
    expect(screen.getByTestId("inner-b")).toHaveTextContent("Hello");
  });

  it("behaves as a normal provider when inherit has no ancestor", () => {
    render(
      <PresentationI18nProvider messages={MESSAGES} inherit>
        <Probe id="inner-a" />
      </PresentationI18nProvider>,
    );
    act(() => switchTo?.("zh-TW"));
    expect(screen.getByTestId("inner-a")).toHaveTextContent("你好");
  });
});
