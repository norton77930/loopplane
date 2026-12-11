import { render, screen } from "@testing-library/react";

import { AppShell } from "../components/AppShell";

describe("AppShell characterization", () => {
  it("keeps the presentation slots in the application shell", () => {
    render(
      <AppShell
        rail={<nav>Rail</nav>}
        sidebar={<div>Conversations</div>}
        header={<header>Conversation header</header>}
        banner={<div>Connection problem</div>}
        composer={<div>Prompt composer</div>}
        panel={<aside>Inspection</aside>}
      >
        <main>Messages</main>
      </AppShell>,
    );

    expect(screen.getByText("Rail")).toBeInTheDocument();
    expect(screen.getByText("Conversations")).toBeInTheDocument();
    expect(screen.getByText("Conversation header")).toBeInTheDocument();
    expect(screen.getByText("Connection problem")).toBeInTheDocument();
    expect(screen.getByText("Messages")).toBeInTheDocument();
    expect(screen.getByText("Prompt composer")).toBeInTheDocument();
    expect(screen.getByText("Inspection")).toBeInTheDocument();
  });

  it("marks an empty conversation so the stage can center", () => {
    const { container } = render(
      <AppShell
        rail={<nav>Rail</nav>}
        sidebar={<div>Conversations</div>}
        header={<header>Conversation header</header>}
        composer={<div>Prompt composer</div>}
        chatStage="empty"
      >
        <main>Messages</main>
      </AppShell>,
    );

    expect(container.querySelector(".shell")).toHaveAttribute("data-chat-stage", "empty");
  });
});
