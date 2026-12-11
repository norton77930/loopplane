import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { IconRail, useTranslation as useSharedTranslation } from "@loopplane/cowork-presentation";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { RailPrefs } from "../components/RailPrefs";
import { SessionSidebar } from "../components/SessionSidebar";
import { DesktopI18nProvider, __messages, useTranslation } from "../i18n";

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      return name === "__tests__" ? [] : sourceFiles(path);
    }
    return /\.tsx?$/.test(name) && !/\.d\.ts$/.test(name) ? [path] : [];
  });
}

/** Every literal key a source tree passes to `t("…")` or hands on as a message key. */
function literalKeys(dir: string): string[] {
  const keys = new Set<string>();
  for (const file of sourceFiles(dir)) {
    for (const match of readFileSync(file, "utf8").matchAll(
      /(?:\bt\(\s*|messageKey=|Key:\s*)"([A-Za-z0-9_.]+)"/g,
    )) {
      keys.add(match[1]!);
    }
  }
  return [...keys].sort();
}

// Not `new URL("<path>", import.meta.url)`: Vite rewrites that into a data URL.
const HERE = dirname(fileURLToPath(import.meta.url));
const SHARED_KEYS = literalKeys(
  join(HERE, "..", "..", "..", "..", "packages", "cowork-presentation", "src", "components"),
);
const DESKTOP_KEYS = literalKeys(join(HERE, ".."));

/** Resolves a key the way a shared component does, and the way Desktop chrome does. */
function Probe({ keys, own }: { keys: string[]; own: boolean }) {
  const shared = useSharedTranslation();
  const desktop = useTranslation();
  const t = own ? desktop.t : shared.t;
  return (
    <ul>
      {keys.map((key) => (
        <li key={key} data-key={key}>
          {t(key)}
        </li>
      ))}
    </ul>
  );
}

function unresolved(keys: string[], own: boolean, locale: string): string[] {
  localStorage.setItem("loopplane-locale", locale);
  const { container, unmount } = render(
    <DesktopI18nProvider>
      <Probe keys={keys} own={own} />
    </DesktopI18nProvider>,
  );
  const missing = [...container.querySelectorAll("li")]
    .filter((li) => li.textContent === li.getAttribute("data-key"))
    .map((li) => li.getAttribute("data-key")!);
  unmount();
  return missing;
}

function sidebar() {
  return render(
    <DesktopI18nProvider>
      <IconRail
        onNewConversation={() => undefined}
        onToggleConversations={() => undefined}
        conversationsOpen
        onOpenSettings={() => undefined}
      >
        <RailPrefs />
      </IconRail>
      <SessionSidebar
        sessions={[{ session_id: "s1", title: "Fix the CI failure" }]}
        workspaces={[
          { id: "w1", label: "loopplane", availability: "relink_required", actions: [] },
        ]}
        selectedWorkspaceId="w1"
        onSelectSession={() => undefined}
        onNewSession={() => undefined}
        onToggleStar={() => undefined}
        onDeleteSession={() => undefined}
        onForkSession={() => undefined}
        onBindWorkspace={() => undefined}
        onRelinkWorkspace={() => undefined}
        onSelectWorkspace={() => undefined}
        onRemove={() => undefined}
      />
    </DesktopI18nProvider>,
  );
}

describe("Desktop chrome localization", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("starts in English", () => {
    sidebar();

    expect(screen.getByText("New conversation")).toBeInTheDocument();
    expect(screen.getByText("Moved")).toBeInTheDocument();
  });

  it("switches the whole sidebar when the language changes", () => {
    sidebar();

    fireEvent.change(screen.getByLabelText("Language"), {
      target: { value: "zh-TW" },
    });

    expect(screen.getByText("新對話")).toBeInTheDocument();
    expect(screen.getByText("已移動")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "設定" })).toBeInTheDocument();
    expect(screen.queryByText("New conversation")).not.toBeInTheDocument();
  });

  it("interpolates into a translated string", () => {
    sidebar();

    fireEvent.change(screen.getByLabelText("Language"), {
      target: { value: "zh-TW" },
    });

    // The switcher relabels itself along with everything else.
    expect(screen.getByLabelText("語言")).toBeInTheDocument();
    expect(screen.getByLabelText("移除資料夾 loopplane")).toBeInTheDocument();
  });

  it("never translates the fixed packaged-smoke locators", () => {
    // `Find-UniqueElement` matches these names literally, so a locale change
    // must not touch them.
    sidebar();
    fireEvent.change(screen.getByLabelText("Language"), {
      target: { value: "zh-TW" },
    });

    expect(
      screen.getByRole("button", { name: "LoopPlane smoke new session" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("list", { name: "LoopPlane smoke session list" }),
    ).toBeInTheDocument();
  });

  it("translates every string it owns", async () => {
    // A key present in English and missing in zh-TW renders as the key itself,
    // which is how "posture.plan" ends up in the middle of a Chinese sentence.
    const module = await import("../i18n");
    const source = (module as unknown as { __messages?: unknown }).__messages;
    expect(source).toBeDefined();
    const maps = source as Record<string, Record<string, string>>;
    const missing = Object.keys(maps.en!).filter((key) => !maps["zh-TW"]![key]);

    expect(missing, `untranslated: ${missing.join(", ")}`).toEqual([]);
  });

  it.each(["en", "zh-TW"])(
    "resolves every key the shared components ask for in %s",
    (locale) => {
      // The empty-state heading rendered the literal "empty.title" and the
      // Agent controls tab rendered "agentControls.title": the keys lived only
      // in the shared package's default map, which a host that passes its own
      // messages replaced entirely.
      expect(SHARED_KEYS.length).toBeGreaterThan(50);
      expect(unresolved(SHARED_KEYS, false, locale)).toEqual([]);
    },
  );

  it.each(["en", "zh-TW"])(
    "resolves every key the Desktop renderer asks for in %s",
    (locale) => {
      expect(DESKTOP_KEYS.length).toBeGreaterThan(50);
      expect(unresolved(DESKTOP_KEYS, true, locale)).toEqual([]);
    },
  );

  it("holds the five tool outcome words of spec 096 in both languages, exactly as agreed", async () => {
    const { __messages } = await import("../i18n");
    const agreed = {
      "tool.outcome.completed": ["Completed", "已完成"],
      "tool.outcome.refusedByYou": ["Refused by you", "你已拒絕"],
      "tool.outcome.refusedOutside": ["Refused: outside the folder", "已拒絕：超出資料夾範圍"],
      "tool.outcome.failed": ["Failed", "失敗"],
      "tool.outcome.cancelled": ["Cancelled", "已取消"],
    } as const;

    for (const [key, [en, zh]] of Object.entries(agreed)) {
      expect(__messages.en[key], key).toBe(en);
      expect(__messages["zh-TW"][key], key).toBe(zh);
    }
  });

  it("keeps the English no-folder line exactly as 095 worded it", async () => {
    const { __messages } = await import("../i18n");

    expect(__messages.en["composer.toolsOff"]).toBe(
      "File tools are off. Bind a folder so I can read and change the files in it.",
    );
  });

  it("leaves the shared outcome vocabulary alone: the web app still reads success and failure", () => {
    // Desktop words the rows through its own keys; the shared map is Web's too.
    localStorage.setItem("loopplane-locale", "en");
    const { container } = render(
      <DesktopI18nProvider>
        <Probe keys={["toolRow.state.success", "toolRow.state.failure", "toolRow.state.denied"]} own={false} />
      </DesktopI18nProvider>,
    );

    expect([...container.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "success",
      "failure",
      "Denied by you",
    ]);
  });

  it("remembers the choice under the key Web also uses", () => {
    sidebar();

    fireEvent.change(screen.getByLabelText("Language"), {
      target: { value: "zh-TW" },
    });

    expect(localStorage.getItem("loopplane-locale")).toBe("zh-TW");
  });

  it("names no session, workspace or project on screen", () => {
    const OUT_EN = /\b(session|workspace|project)s?\b/i;
    const OUT_ZH = /工作階段|工作區|專案|會話/;
    const bad = [
      ...Object.entries(__messages.en).filter(([, value]) => OUT_EN.test(value)),
      ...Object.entries(__messages["zh-TW"]).filter(([, value]) => OUT_ZH.test(value)),
    ].map(([key]) => key);
    expect(bad).toEqual([]);
  });
});
