import { fireEvent, render, screen } from "@testing-library/react";

import { I18nProvider, t, useTranslation } from "../i18n/i18n";
import { en, zhTW } from "../i18n/strings";

describe("i18n", () => {
  beforeEach(() => localStorage.clear());

  it("looks up the active locale and never returns a blank", () => {
    expect(t("composer.send", "en")).toBe("Send");
    expect(t("composer.send", "zh-TW")).toBe("傳送");
    // a key absent from every map falls back to the key itself (never blank — FR-003)
    expect(t("totally.missing", "zh-TW")).toBe("totally.missing");
  });

  it("switches and persists the locale through the provider", () => {
    function Probe() {
      const { t, locale, setLocale } = useTranslation();
      return (
        <div>
          <span data-testid="label">{t("header.inspect")}</span>
          <span data-testid="locale">{locale}</span>
          <button type="button" onClick={() => setLocale("zh-TW")}>
            switch
          </button>
        </div>
      );
    }

    const view = render(
      <I18nProvider>
        <Probe />
      </I18nProvider>,
    );
    expect(screen.getByTestId("label").textContent).toBe("Inspect");
    fireEvent.click(screen.getByText("switch"));
    expect(screen.getByTestId("label").textContent).toBe("檢視");
    expect(localStorage.getItem("loopplane-locale")).toBe("zh-TW");

    view.unmount();
    render(
      <I18nProvider>
        <Probe />
      </I18nProvider>,
    );
    expect(screen.getByTestId("locale").textContent).toBe("zh-TW"); // restored from storage
  });

  it("keeps extracted shell and inspection keys translated in both locales", () => {
    const keys = [
      "navigation.close",
      "navigation.label",
      "inspection.dismiss",
      "inspection.panel",
      "inspection.close",
      "inspection.categories",
      "inspection.approval",
      "inspection.readOnly",
      "inspection.searchMemory",
      "inspection.searchMemoryPlaceholder",
    ] as const;

    for (const locale of ["en", "zh-TW"] as const) {
      for (const key of keys) {
        const value = t(key, locale);
        expect(value.trim(), `${locale}:${key}`).not.toBe("");
        expect(value, `${locale}:${key}`).not.toBe(key);
      }
    }
  });

  it("translates the web fixes F3/F7 keys in both locales, with zh-TW not left in English", () => {
    const keys = [
      "sidebar.logout",
      "sidebar.deleteSelected",
      "composer.attach",
      "composer.activeModel",
      "composer.toggleInspect",
      "attachment.uploading",
      "attachment.done",
      "attachment.error",
      "empty.example.summarize",
      "empty.example.explain",
      "empty.example.tools",
      "action.fork",
      "terminated.label",
      "terminated.turn.one",
      "terminated.turn.other",
      "terminated.reason.natural-completion",
      "terminated.reason.turn-budget-exhausted",
      "terminated.reason.cancelled",
      "terminated.reason.unrecoverable-error",
      "terminated.reason.budget-exceeded",
      "settings.editingOff",
    ] as const;

    for (const key of keys) {
      const en = t(key, "en");
      const zh = t(key, "zh-TW");
      expect(en.trim(), `en:${key}`).not.toBe("");
      expect(en, `en:${key}`).not.toBe(key);
      expect(zh, `zh-TW:${key}`).not.toBe(key);
      expect(zh, `zh-TW:${key}`).not.toBe(en);
      expect(zh, `zh-TW:${key}`).toMatch(/[㐀-鿿]/);
    }
  });

  it("synchronizes the document language with the selected locale", () => {
    function Probe() {
      const { setLocale } = useTranslation();
      return (
        <button type="button" onClick={() => setLocale("zh-TW")}>switch language</button>
      );
    }

    render(
      <I18nProvider>
        <Probe />
      </I18nProvider>,
    );
    expect(document.documentElement.lang).toBe("en");

    fireEvent.click(screen.getByRole("button", { name: "switch language" }));
    expect(document.documentElement.lang).toBe("zh-TW");
  });

  it("ends Chinese sentences with a full-width stop, never an ASCII one", () => {
    const ascii = Object.entries(zhTW).filter(([, value]) => /[^.]\.$/.test(value) || /[^?]\?$/.test(value));
    // "..." (an ellipsis on a loading line) is fine; a single trailing "." or "?" is not.
    expect(ascii.map(([key]) => key)).toEqual([]);
  });

  it("names no session, workspace or project on screen", () => {
    const OUT_EN = /\b(session|workspace|project)s?\b/i;
    const OUT_ZH = /工作階段|工作區|專案|會話/;
    const bad = [
      ...Object.entries(en).filter(([, value]) => OUT_EN.test(value)),
      ...Object.entries(zhTW).filter(([, value]) => OUT_ZH.test(value)),
    ].map(([key]) => key);
    expect(bad).toEqual([]);
  });
});
