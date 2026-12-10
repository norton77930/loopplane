import { useEffect, useState } from "react";

import { followSystemTheme, initTheme, toggleTheme, type Theme } from "../theme";

/**
 * The theme both apps show: the stored choice, else the OS theme, which it keeps
 * following until the person picks one. `toggle` stores the pick.
 */
export function useTheme(): { theme: Theme; toggle: () => void } {
  const [theme, setTheme] = useState<Theme>(() => initTheme());
  useEffect(() => followSystemTheme(setTheme), []);
  return { theme, toggle: () => setTheme((current) => toggleTheme(current)) };
}
