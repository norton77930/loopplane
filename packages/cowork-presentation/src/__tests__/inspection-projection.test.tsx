import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CapabilitySettingsView } from "../components/CapabilitySettingsView";
import { InspectionPanel } from "../components/InspectionPanel";
import type { PresentationCapability } from "../models";

describe("Inspection host projections", () => {
  it("uses the same honest labels for priced and available host inspection status", () => {
    const inspection = {
      sessionId: "session-1",
      skills: [], tools: [], mcp: [], memory: [], unavailable: false,
      cost: { status: "priced" as const },
      context: { status: "available" as const },
      uploads: { status: "unknown" as const },
      artifacts: { status: "read_only" as const },
    };
    render(<InspectionPanel inspection={inspection} />);

    expect(screen.getAllByText("Priced")).toHaveLength(1);
    expect(screen.getAllByText("Available")).toHaveLength(1);
    expect(screen.getAllByText("Unknown")).toHaveLength(1);
    expect(screen.getAllByText("Read only")).toHaveLength(1);
  });

  it("marks absent capability projections unavailable instead of rendering an empty success state", () => {
    render(
      <CapabilitySettingsView
        title="Capability settings"
        categoriesLabel="Settings categories"
        backLabel="Back"
        tabs={[{ id: "capabilities", label: "Capabilities" }]}
        capabilities={null}
        renderTab={() => <p>Host-owned settings only.</p>}
      />,
    );

    expect(screen.getByRole("status")).toHaveTextContent("Capability status unavailable.");
  });

  it("says what the host is waiting for instead of unavailable, until the projection arrives (#59)", () => {
    const view = (capabilities: PresentationCapability[] | null) => (
      <CapabilitySettingsView
        title="Capability settings"
        categoriesLabel="Settings categories"
        backLabel="Back"
        tabs={[{ id: "capabilities", label: "Capabilities" }]}
        capabilities={capabilities}
        capabilitiesPendingText="Asking the runtime…"
        renderTab={() => <p>Host-owned settings only.</p>}
      />
    );
    const { rerender } = render(view(null));
    expect(screen.getByRole("status").textContent).toBe("Asking the runtime…");

    rerender(view([{ id: "mcp", label: "MCP", available: true, actions: [], status: "available" }]));
    expect(screen.queryByText("Asking the runtime…")).toBeNull();
    expect(screen.getByLabelText("Capability status")).toHaveTextContent("MCP");
  });
});
