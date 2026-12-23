import { useTranslation } from "../i18n/i18n";
import { useTheme } from "../theme/theme";

// A light/dark toggle bound to the theme module (FR-013). Shows the theme in use: the stored
// choice, else the OS theme (followed live until a choice is stored). A click flips and persists,
// and the title says to what.
export function ThemeToggle() {
  const { t } = useTranslation();
  const { theme, toggle } = useTheme();
  const current = theme === "dark" ? t("theme.dark") : t("theme.light");
  return (
    <button
      type="button"
      className="theme-toggle"
      aria-label={`${t("theme.toggle")}: ${current}`}
      title={theme === "dark" ? t("theme.switchLight") : t("theme.switchDark")}
      onClick={toggle}
    >
      {current}
    </button>
  );
}
