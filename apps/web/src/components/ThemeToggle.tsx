import { useTranslation } from "../i18n/i18n";
import { useTheme } from "../theme/theme";

// A light/dark toggle bound to the theme module (FR-013). Shows the stored choice, else the
// OS theme (followed live until a choice is stored), and flips + persists on click.
export function ThemeToggle() {
  const { t } = useTranslation();
  const { theme, toggle } = useTheme();
  return (
    <button
      type="button"
      className="theme-toggle"
      aria-label={t("theme.toggle")}
      title={theme === "dark" ? t("theme.switchLight") : t("theme.switchDark")}
      onClick={toggle}
    >
      {theme === "dark" ? t("theme.light") : t("theme.dark")}
    </button>
  );
}
