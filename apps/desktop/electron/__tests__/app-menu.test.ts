import { describe, expect, it } from "vitest";

import { packagedMenuTemplate } from "../app-menu";

const roles = (items: ReturnType<typeof packagedMenuTemplate>): string[] =>
  items.flatMap((item) => [
    ...(item.role ? [item.role] : []),
    ...(Array.isArray(item.submenu) ? roles(item.submenu) : []),
  ]);

describe("the menu of a packaged app (#180)", () => {
  it.each(["win32", "linux", "darwin"] as const)("offers what Electron's own does, but no reload (%s)", (platform) => {
    const offered = roles(packagedMenuTemplate(platform));
    expect(offered).toEqual([
      ...(platform === "darwin" ? ["appMenu"] : []),
      "fileMenu",
      "editMenu",
      "viewMenu",
      "toggleDevTools",
      "resetZoom",
      "zoomIn",
      "zoomOut",
      "togglefullscreen",
      "windowMenu",
    ]);
  });

  it("spells out the view menu, whose own items would include the reload", () => {
    const view = packagedMenuTemplate("win32").find((item) => item.role === "viewMenu");
    expect(Array.isArray(view?.submenu)).toBe(true);
  });
});
