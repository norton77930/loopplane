import { render, screen } from "@testing-library/react";

import { CommandPalette } from "../components/CommandPalette";
import { Composer } from "../components/Composer";
import { Login } from "../components/Login";
import { ModelSelector } from "../components/ModelSelector";
import { I18nProvider } from "../i18n/i18n";

const COMMANDS = [{ id: "toggle-inspect", label: "Toggle inspection panel" }];

describe("labels a screen reader hears", () => {
  afterEach(() => localStorage.clear());

  it("are Chinese in zh-TW (composer, login, command palette)", () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(
      <I18nProvider>
        <Login onSubmit={() => undefined} />
        <Composer disabled={false} onSend={() => undefined} commands={COMMANDS} value="/" />
      </I18nProvider>,
    );

    expect(screen.getByLabelText("存取權杖", { selector: "input" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "輸入訊息" })).toBeInTheDocument();
    expect(screen.getByRole("listbox", { name: "指令" })).toBeInTheDocument();
  });

  it("name the mention list in Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(
      <I18nProvider>
        <CommandPalette
          text="@w"
          commands={[]}
          loadMentions={async () => ["writer"]}
          onRunCommand={() => undefined}
          onInsertMention={() => undefined}
        />
      </I18nProvider>,
    );
    expect(await screen.findByRole("listbox", { name: "提及" })).toBeInTheDocument();
  });

  it("name the model selector in Chinese", async () => {
    localStorage.setItem("loopplane-locale", "zh-TW");
    render(
      <I18nProvider>
        <ModelSelector
          client={{ listModels: async () => [{ id: "m1", label: "M1" }] } as never}
          value={null}
          onChange={() => undefined}
          scope="next"
        />
      </I18nProvider>,
    );
    expect(await screen.findByLabelText("下一個對話的模型")).toBeInTheDocument();
  });

  it("stay as they were in English", () => {
    render(
      <>
        <Login onSubmit={() => undefined} />
        <Composer disabled={false} onSend={() => undefined} commands={COMMANDS} value="/" />
      </>,
    );
    expect(screen.getByLabelText("access token")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "prompt" })).toBeInTheDocument();
    expect(screen.getByRole("listbox", { name: "commands" })).toBeInTheDocument();
  });
});
