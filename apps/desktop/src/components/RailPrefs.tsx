/**
 * Language and theme, on the icon rail until the settings screen takes them (redesign #77).
 */

import { useTheme } from "@loopplane/cowork-presentation";

import { DESKTOP_LOCALES, useTranslation } from "../i18n";

export function RailPrefs() {
  const { t, locale, setLocale } = useTranslation();
  // The stored choice, else the OS theme, followed live until a choice is stored.
  const { theme, toggle } = useTheme();
  const themeLabel = theme === "dark" ? t("sidebar.toLight") : t("sidebar.toDark");
  return (
    <>
      <select
        className="sidebar-language"
        aria-label={t("sidebar.language")}
        value={locale}
        onChange={(event) =>
          setLocale(event.target.value as (typeof DESKTOP_LOCALES)[number]["id"])
        }
      >
        {DESKTOP_LOCALES.map((option) => (
          <option key={option.id} value={option.id}>
            {option.label}
          </option>
        ))}
      </select>
      {/* The glyph is the theme in use; the name says what a press does. */}
      <button
        type="button"
        className="sidebar-theme-toggle"
        aria-label={themeLabel}
        title={themeLabel}
        onClick={toggle}
      >
        {theme === "dark" ? "☾" : "☀"}
      </button>
    </>
  );
}
