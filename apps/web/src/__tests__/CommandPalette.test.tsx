import { fireEvent, render, screen } from "@testing-library/react";

import { CommandPalette } from "../components/CommandPalette";

const COMMANDS = [{ id: "toggle-inspect", label: "Toggle inspection panel" }];

describe("CommandPalette", () => {
  it("lists frontend commands on slash and runs one", () => {
    const onRunCommand = vi.fn();
    render(
      <CommandPalette
        text="/"
        commands={COMMANDS}
        loadMentions={async () => []}
        onRunCommand={onRunCommand}
        onInsertMention={() => undefined}
      />,
    );
    fireEvent.click(screen.getByText("Toggle inspection panel"));
    expect(onRunCommand).toHaveBeenCalledWith("toggle-inspect");
  });

  it("shows what each command does when its data carries a description", () => {
    render(
      <CommandPalette
        text="/"
        commands={[{ id: "other", label: "Other command", description: "Does the other thing." }]}
        loadMentions={async () => []}
        onRunCommand={() => undefined}
        onInsertMention={() => undefined}
      />,
    );
    expect(screen.getByRole("button", { name: "Other command" })).toHaveAccessibleDescription("Does the other thing.");
    expect(screen.getByText("Does the other thing.")).toBeVisible();
  });

  it("describes the built-in inspect command from the vocabulary", () => {
    render(
      <CommandPalette
        text="/"
        commands={COMMANDS}
        loadMentions={async () => []}
        onRunCommand={() => undefined}
        onInsertMention={() => undefined}
      />,
    );
    expect(
      screen.getByText("Show or hide the panel that lists skills, tools, MCP servers and memory."),
    ).toBeVisible();
  });

  it("autocompletes @-mentions from the inspection data", async () => {
    const onInsertMention = vi.fn();
    const loadMentions = vi.fn().mockResolvedValue(["writer", "search"]);
    render(
      <CommandPalette
        text="@wr"
        commands={[]}
        loadMentions={loadMentions}
        onRunCommand={() => undefined}
        onInsertMention={onInsertMention}
      />,
    );
    expect(await screen.findByText("@writer")).toBeInTheDocument();
    fireEvent.click(screen.getByText("@writer"));
    expect(onInsertMention).toHaveBeenCalledWith("writer");
    expect(loadMentions).toHaveBeenCalledWith("wr");
  });

  it("never offers a backend-semantic command", () => {
    render(
      <CommandPalette
        text="/"
        commands={COMMANDS}
        loadMentions={async () => []}
        onRunCommand={() => undefined}
        onInsertMention={() => undefined}
      />,
    );
    expect(screen.queryByText(/compact|schedule|plan mode/i)).toBeNull();
  });
});
