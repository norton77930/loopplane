import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiClient, ApiError } from "../api/client";
import type { RawEvent } from "../api/types";
import { AppRoot } from "../AppRoot";

const TOKEN_KEY = "loopplane.token";

function stubClient(overrides: Partial<ApiClient> = {}): ApiClient {
  return {
    openSession: async () => ({ session_id: "s1" }),
    streamSession: async function* (): AsyncGenerator<RawEvent> {
      // no events
    },
    submit: async () => ({}),
    listSessions: async () => [],
    answerApproval: async () => undefined,
    answerQuestion: async () => undefined,
    cancel: async () => undefined,
    listModels: async () => [],
    uploadFile: async () => ({ reference: "r", name: "f" }),
    ...overrides,
  } as unknown as ApiClient;
}

beforeEach(() => sessionStorage.clear());

describe("AppRoot", () => {
  it("shows only the login screen when there is no token", () => {
    render(<AppRoot makeClient={() => stubClient()} />);

    expect(screen.getByLabelText("access token")).toBeInTheDocument();
    expect(screen.queryByLabelText("prompt")).not.toBeInTheDocument();
  });

  it("logs in with a token and shows the authenticated app", async () => {
    let captured: string | undefined;
    render(
      <AppRoot
        makeClient={(token) => {
          captured = token;
          return stubClient();
        }}
      />,
    );

    fireEvent.change(screen.getByLabelText("access token"), {
      target: { value: "tok-alice" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(captured).toBe("tok-alice");
    expect(await screen.findByLabelText("prompt")).toBeInTheDocument();
    expect(screen.queryByLabelText("access token")).not.toBeInTheDocument();
  });

  it("stays logged in when a token is already stored for the tab", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-stored");
    render(<AppRoot makeClient={() => stubClient()} />);

    expect(await screen.findByLabelText("prompt")).toBeInTheDocument();
  });

  it("logs out and clears the stored token", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-stored");
    render(<AppRoot makeClient={() => stubClient()} />);

    await screen.findByLabelText("prompt");
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));

    expect(screen.getByLabelText("access token")).toBeInTheDocument();
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it("forgets what the device noted about conversations when logging out", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-stored");
    localStorage.setItem("loopplane-conversation-notes", JSON.stringify({ s1: { state: "completed" } }));
    render(<AppRoot makeClient={() => stubClient()} />);

    await screen.findByLabelText("prompt");
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));

    expect(screen.getByLabelText("access token")).toBeInTheDocument();
    expect(localStorage.getItem("loopplane-conversation-notes")).toBeNull();
  });

  it("drops notes a closed tab left behind before the next person's login reads them", async () => {
    // The token lives in sessionStorage and goes with the tab; the notes do not.
    localStorage.setItem("loopplane-conversation-notes", JSON.stringify({ s1: { state: "completed" } }));
    render(<AppRoot makeClient={() => stubClient()} />);

    fireEvent.change(screen.getByLabelText("access token"), { target: { value: "tok-bob" } });
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    await screen.findByLabelText("prompt");
    expect(localStorage.getItem("loopplane-conversation-notes")).toBeNull();
  });

  it("renders Log out inside the app shell, not above it", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-stored");
    render(<AppRoot makeClient={() => stubClient()} />);

    await screen.findByLabelText("prompt");
    const logout = screen.getByRole("button", { name: "Log out" });

    expect(logout.closest(".icon-rail")).not.toBeNull();
    expect(logout.closest(".shell")).not.toBeNull();
  });

  it("returns to login on a 401 without leaking the token", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-secret");
    render(
      <AppRoot
        makeClient={() =>
          stubClient({
            submit: async () => {
              throw new ApiError(401);
            },
          })
        }
      />,
    );

    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "hi" } });
    fireEvent.click(screen.getByText("Send"));

    await waitFor(() =>
      expect(screen.getByLabelText("access token")).toBeInTheDocument(),
    );
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
    expect(document.body.textContent).not.toContain("tok-secret");
    expect(screen.getByRole("alert")).toHaveTextContent("This access token was not accepted.");
  });

  // #49/#85: the first send with a wrong token answers 401 on opening the session.
  async function sendWithWrongToken() {
    sessionStorage.setItem(TOKEN_KEY, "tok-wrong");
    render(
      <AppRoot
        makeClient={(token) =>
          token === "tok-wrong"
            ? stubClient({
                openSession: async () => {
                  throw new ApiError(401);
                },
              })
            : stubClient()
        }
      />,
    );

    fireEvent.change(await screen.findByLabelText("prompt"), {
      target: { value: "please keep this" },
    });
    fireEvent.click(screen.getByText("Send"));
    return screen.findByRole("alert");
  }

  it("keeps the typed message through a rejected token and puts it back after logging in", async () => {
    const alert = await sendWithWrongToken();
    expect(alert).toHaveTextContent("This access token was not accepted.");
    expect(alert).toHaveTextContent("Paste the token your host printed at start-up, then log in again.");

    fireEvent.change(screen.getByLabelText("access token"), { target: { value: "tok-right" } });
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByLabelText("prompt")).toHaveValue("please keep this");
  });

  it("tells the person their message is kept when the token was rejected", async () => {
    const alert = await sendWithWrongToken();
    expect(alert).toHaveTextContent(
      "Your message is kept and will be back in the message box after you log in.",
    );
  });

  it("keeps the composer text when a request other than a send is refused", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-wrong");
    const now = new Date().toISOString();
    render(
      <AppRoot
        makeClient={(token) =>
          token === "tok-wrong"
            ? stubClient({
                listSessions: async () => [
                  { session_id: "old", label: "Alpha", last_active_at: now, created_at: now, starred: false, model: null },
                ],
                messages: async () => ({ open: true, running: false, stored: true, items: [] }),
                // eslint-disable-next-line require-yield
                streamSession: async function* (): AsyncGenerator<RawEvent> {
                  throw new ApiError(401);
                },
              })
            : stubClient()
        }
      />,
    );

    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "half typed" } });
    fireEvent.click(await screen.findByText("Alpha"));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Your message is kept");
    fireEvent.change(screen.getByLabelText("access token"), { target: { value: "tok-right" } });
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByLabelText("prompt")).toHaveValue("half typed");
  });

  const upload = async (file: File) => {
    if (file.name === "slow.png") return new Promise<never>(() => undefined);
    return { reference: `ref-${file.name}`, name: file.name };
  };
  const inComposer = () => [...document.querySelectorAll(".attachment-name")].map((name) => name.textContent);
  /** Attach images (they need no leave from the host) and wait until those that end have ended. */
  async function attach(...names: string[]) {
    fireEvent.change(screen.getByLabelText("attach files"), {
      target: { files: names.map((name) => new File(["x"], name, { type: "image/png" })) },
    });
    await waitFor(() => expect(inComposer()).toEqual(expect.arrayContaining(names)));
    const ended = names.filter((name) => name !== "slow.png").length;
    await waitFor(() => expect(document.querySelectorAll(".attachment-done").length).toBeGreaterThanOrEqual(ended));
  }
  async function logInAgain() {
    fireEvent.change(await screen.findByLabelText("access token"), { target: { value: "tok-right" } });
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));
    await screen.findByLabelText("prompt");
  }

  // #50: a file is never lost when sending fails, also when it fails on a refused token.
  it.each(["opening the conversation", "the send itself"])(
    "keeps the files of a message through a token refused on %s, and they can be sent again",
    async (where) => {
      sessionStorage.setItem(TOKEN_KEY, "tok-wrong");
      const refuse = async () => {
        throw new ApiError(401);
      };
      const submit = vi.fn(async () => ({}));
      render(
        <AppRoot
          makeClient={(token) =>
            token === "tok-right"
              ? stubClient({ uploadFile: upload, submit } as unknown as Partial<ApiClient>)
              : stubClient({
                  uploadFile: upload,
                  ...(where === "the send itself" ? { submit: refuse } : { openSession: refuse }),
                } as unknown as Partial<ApiClient>)
          }
        />,
      );
      await screen.findByLabelText("prompt");
      await attach("a.png", "b.png");
      fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "look at these" } });
      fireEvent.click(screen.getByText("Send"));

      await logInAgain();
      expect(screen.getByLabelText("prompt")).toHaveValue("look at these");
      expect(inComposer()).toEqual(["a.png", "b.png"]);

      fireEvent.click(screen.getByText("Send"));
      await waitFor(() => expect(submit).toHaveBeenCalledTimes(1));
      expect(submit.mock.calls[0]).toEqual([
        "s1",
        "look at these",
        { uploads: [{ reference: "ref-a.png" }, { reference: "ref-b.png" }] },
      ]);
      expect(inComposer()).toEqual([]);
    },
  );

  it("keeps the files in the composer when a request other than a send is refused, without one still uploading", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-wrong");
    const now = new Date().toISOString();
    render(
      <AppRoot
        makeClient={(token) =>
          stubClient({
            uploadFile: upload,
            ...(token === "tok-wrong"
              ? {
                  listSessions: async () => [
                    { session_id: "old", label: "Alpha", last_active_at: now, created_at: now, starred: false, model: null },
                  ],
                  messages: async () => ({ open: true, running: false, stored: true, items: [] }),
                  // eslint-disable-next-line require-yield
                  streamSession: async function* (): AsyncGenerator<RawEvent> {
                    throw new ApiError(401);
                  },
                }
              : {}),
          } as unknown as Partial<ApiClient>)
        }
      />,
    );
    await screen.findByLabelText("prompt");
    await attach("a.png", "slow.png");
    fireEvent.click(await screen.findByText("Alpha"));

    await logInAgain();
    expect(inComposer()).toEqual(["a.png"]);
  });

  it("does not carry files past a voluntary log out", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-stored");
    render(<AppRoot makeClient={() => stubClient({ uploadFile: upload } as unknown as Partial<ApiClient>)} />);
    await screen.findByLabelText("prompt");
    await attach("a.png");
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));

    await logInAgain();
    expect(inComposer()).toEqual([]);
  });

  it("does not carry a typed message past a voluntary log out", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-stored");
    render(<AppRoot makeClient={() => stubClient()} />);

    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "draft" } });
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    fireEvent.change(screen.getByLabelText("access token"), { target: { value: "tok-next" } });
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByLabelText("prompt")).toHaveValue("");
  });

  it("does not call a voluntary log out a failed sign-in", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-secret");
    render(<AppRoot makeClient={() => stubClient()} />);

    fireEvent.click(await screen.findByRole("button", { name: "Log out" }));

    expect(screen.getByLabelText("access token")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
