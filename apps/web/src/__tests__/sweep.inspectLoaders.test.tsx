import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import type { ApiClient } from "../api/client";
import { InspectionPanel } from "../components/InspectionPanel";
import { I18nProvider } from "../i18n/i18n";

describe("InspectionPanel loaders identity", () => {
  it("does not refetch when the parent re-renders with the same client", async () => {
    const inspectSkills = vi.fn(async () => ({ skills: [], problems: [] }));
    const inspectTools = vi.fn(async () => []);
    const inspectMcp = vi.fn(async () => []);
    const inspectMemory = vi.fn(async () => []);
    const client = { inspectSkills, inspectTools, inspectMcp, inspectMemory } as unknown as ApiClient;

    const view = render(
      <I18nProvider>
        <InspectionPanel client={client} />
      </I18nProvider>,
    );
    // A fresh element each time, as when App re-renders on a streamed event.
    const rerenderParent = () => {
      for (let i = 0; i < 3; i += 1) {
        view.rerender(
          <I18nProvider>
            <InspectionPanel client={client} />
          </I18nProvider>,
        );
      }
    };

    // Each tab mounts (and fetches) once when first opened.
    for (const [tab, spy] of [
      ["Skills", inspectSkills],
      ["Tools", inspectTools],
      ["MCP", inspectMcp],
      ["Memory", inspectMemory],
    ] as const) {
      fireEvent.click(screen.getByRole("tab", { name: tab }));
      await waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
      rerenderParent();
      expect(spy).toHaveBeenCalledTimes(1);
    }
  });
});
