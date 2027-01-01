import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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

  it("shows no note of the person before in the list after a login (#86)", async () => {
    const now = new Date().toISOString();
    const client = stubClient({
      listSessions: async () => [
        { session_id: "s1", label: "Alpha", last_active_at: now, created_at: now, starred: false, model: null },
      ],
    });
    const row = async () => (await screen.findByText("Alpha")).closest("li");
    sessionStorage.setItem(TOKEN_KEY, "tok-alice");
    localStorage.setItem("loopplane-conversation-notes", JSON.stringify({ s1: { state: "failed" } }));
    const before = render(<AppRoot makeClient={() => client} />);
    expect(await row()).toHaveTextContent("Failed");

    // Alice closes the tab: her token goes with it, the notes stay.
    before.unmount();
    sessionStorage.clear();
    render(<AppRoot makeClient={() => client} />);
    fireEvent.change(screen.getByLabelText("access token"), { target: { value: "tok-bob" } });
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(await row()).not.toHaveTextContent("Failed");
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

  it("keeps the message when the event stream is refused before the send is", async () => {
    let refuseSend!: () => void;
    const sending = new Promise<never>((_resolve, reject) => {
      refuseSend = () => reject(new ApiError(401));
    });
    sessionStorage.setItem(TOKEN_KEY, "tok-wrong");
    render(
      <AppRoot
        makeClient={(token) =>
          token === "tok-wrong"
            ? stubClient({
                submit: () => sending,
                // eslint-disable-next-line require-yield
                streamSession: async function* (): AsyncGenerator<RawEvent> {
                  throw new ApiError(401);
                },
              })
            : stubClient()
        }
      />,
    );
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "please keep this" } });
    fireEvent.click(screen.getByText("Send"));
    await screen.findByLabelText("access token");
    await act(async () => refuseSend());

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

  // Alice sends a message, and its answer, a 401, comes only later.
  async function aliceWaitsForARefusal(nextToken: string, overrides: Partial<ApiClient> = {}) {
    let refuse!: () => void;
    const sending = new Promise<never>((_resolve, reject) => {
      refuse = () => reject(new ApiError(401));
    });
    let clients = 0;
    const makeClient = () => {
      clients += 1;
      return clients === 1 ? stubClient({ submit: () => sending, ...overrides }) : stubClient();
    };
    sessionStorage.setItem(TOKEN_KEY, "tok-alice");
    render(<AppRoot makeClient={makeClient} />);
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "a private message" } });
    fireEvent.click(screen.getByText("Send"));
    await act(async () => undefined);
    return {
      refuse: () => act(async () => refuse()),
      logInNext: async () => {
        fireEvent.change(screen.getByLabelText("access token"), { target: { value: nextToken } });
        fireEvent.click(screen.getByRole("button", { name: "Log in" }));
        return screen.findByLabelText("prompt");
      },
    };
  }

  it.each(["tok-bob", "tok-alice"])(
    "does not log %s out when a request from before the log out is refused",
    async (nextToken) => {
      const { refuse, logInNext } = await aliceWaitsForARefusal(nextToken);
      fireEvent.click(screen.getByRole("button", { name: "Log out" }));
      await logInNext();
      localStorage.setItem("loopplane-conversation-notes", "{}");

      await refuse();

      expect(screen.getByLabelText("prompt")).toHaveValue("");
      expect(sessionStorage.getItem(TOKEN_KEY)).toBe(nextToken);
      expect(localStorage.getItem("loopplane-conversation-notes")).not.toBeNull();
    },
  );

  it("does not log the next person out when the stream was refused first and the send after the log in", async () => {
    const { refuse, logInNext } = await aliceWaitsForARefusal("tok-bob", {
      // eslint-disable-next-line require-yield
      streamSession: async function* (): AsyncGenerator<RawEvent> {
        throw new ApiError(401);
      },
    });
    await screen.findByLabelText("access token");
    await logInNext();

    await refuse();

    expect(screen.getByLabelText("prompt")).toHaveValue("");
    expect(sessionStorage.getItem(TOKEN_KEY)).toBe("tok-bob");
  });

  it("keeps nothing of a request that is refused after a voluntary log out", async () => {
    const { refuse, logInNext } = await aliceWaitsForARefusal("tok-bob");
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));

    await refuse();

    expect(screen.queryByRole("alert")).toBeNull();
    expect(await logInNext()).toHaveValue("");
  });

  it("does not call a voluntary log out a failed sign-in", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-secret");
    render(<AppRoot makeClient={() => stubClient()} />);

    fireEvent.click(await screen.findByRole("button", { name: "Log out" }));

    expect(screen.getByLabelText("access token")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

// #85: the token is tried against the host before the app is shown.
describe("AppRoot at log in", () => {
  const card = () => screen.getByLabelText("access token");
  function submitToken(token: string) {
    fireEvent.change(card(), { target: { value: token } });
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  }
  const failing = (error: Error) => () =>
    stubClient({
      listSessions: async () => {
        throw error;
      },
    });

  it("stays on the card when the token is refused, and does not store it", async () => {
    render(<AppRoot makeClient={failing(new ApiError(401))} />);

    submitToken("tok-wrong");

    expect(await screen.findByRole("alert")).toHaveTextContent("This access token was not accepted.");
    expect(card()).toHaveAttribute("aria-invalid", "true");
    expect(card()).toHaveValue("tok-wrong");
    expect(screen.queryByLabelText("prompt")).not.toBeInTheDocument();
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
    expect(document.body.textContent).not.toContain("tok-wrong");
  });

  // Typed with an input method still on: no header can carry it, so `fetch` throws without
  // asking the host, and that is not the host's fault.
  it("blames the token, not the host, when no request can carry it", async () => {
    const asked = vi.fn();
    const makeClient = (token: string) =>
      new ApiClient({
        authHeader: `Bearer ${token}`,
        fetch: async (_, init) => {
          new Headers(init?.headers);
          asked();
          return new Response("[]");
        },
      });
    render(<AppRoot makeClient={makeClient} />);

    submitToken("權杖");

    expect(await screen.findByRole("alert")).toHaveTextContent("This access token was not accepted.");
    expect(asked).not.toHaveBeenCalled();
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it.each([403, 404, 500])("logs in as before when the check answers %i", async (status) => {
    render(<AppRoot makeClient={failing(new ApiError(status))} />);

    submitToken("tok-alice");

    expect(await screen.findByLabelText("prompt")).toBeInTheDocument();
    expect(sessionStorage.getItem(TOKEN_KEY)).toBe("tok-alice");
  });

  it.each([
    ["the request gets no answer", new TypeError("Failed to fetch")],
    ["a proxy answers 502", new ApiError(502)],
    ["a proxy answers 503", new ApiError(503)],
    ["a proxy answers 504", new ApiError(504)],
  ])("stays on the card and does not store the token when %s", async (_, error) => {
    localStorage.setItem("loopplane-conversation-notes", "{}");
    render(<AppRoot makeClient={failing(error)} />);

    submitToken("tok-alice");

    expect(await screen.findByRole("alert")).toHaveTextContent("The host could not be reached.");
    expect(card()).not.toHaveAttribute("aria-invalid");
    expect(card()).toHaveValue("tok-alice");
    expect(screen.queryByLabelText("prompt")).not.toBeInTheDocument();
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
    expect(localStorage.getItem("loopplane-conversation-notes")).toBe("{}");
    expect(document.body.textContent).not.toContain("tok-alice");
  });

  it("keeps the message and its files while the host cannot be reached, and puts them back", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-wrong");
    let down = true;
    render(
      <AppRoot
        makeClient={(token) =>
          stubClient({
            uploadFile: async (file: File) => ({ reference: `ref-${file.name}`, name: file.name }),
            ...(token === "tok-wrong"
              ? {
                  openSession: async () => {
                    throw new ApiError(401);
                  },
                }
              : {
                  listSessions: async () => {
                    if (down) throw new TypeError("Failed to fetch");
                    return [];
                  },
                }),
          } as unknown as Partial<ApiClient>)
        }
      />,
    );
    fireEvent.change(await screen.findByLabelText("attach files"), {
      target: { files: [new File(["x"], "a.png", { type: "image/png" })] },
    });
    await waitFor(() => expect(document.querySelector(".attachment-done")).not.toBeNull());
    fireEvent.change(screen.getByLabelText("prompt"), { target: { value: "please keep this" } });
    fireEvent.click(screen.getByText("Send"));
    await screen.findByRole("alert");

    submitToken("tok-right");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("The host could not be reached."));
    expect(screen.getByRole("alert")).toHaveTextContent("Your message is kept");

    down = false;
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByLabelText("prompt")).toHaveValue("please keep this");
    expect([...document.querySelectorAll(".attachment-name")].map((name) => name.textContent)).toEqual(["a.png"]);
    expect(sessionStorage.getItem(TOKEN_KEY)).toBe("tok-right");
  });

  it("keeps the message when the next token is refused at log in", async () => {
    sessionStorage.setItem(TOKEN_KEY, "tok-wrong");
    render(
      <AppRoot
        makeClient={(token) =>
          stubClient(
            token === "tok-wrong"
              ? {
                  openSession: async () => {
                    throw new ApiError(401);
                  },
                }
              : {
                  listSessions: async () => {
                    throw new ApiError(401);
                  },
                },
          )
        }
      />,
    );
    fireEvent.change(await screen.findByLabelText("prompt"), { target: { value: "please keep this" } });
    fireEvent.click(screen.getByText("Send"));
    await screen.findByRole("alert");

    submitToken("tok-also-wrong");

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("This access token was not accepted."));
    expect(screen.getByRole("alert")).toHaveTextContent("Your message is kept");
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  /** A host whose answers to the check are given by the test, one per check. */
  function slowHost() {
    const checks: { answer: () => void; refuse: (error: Error) => void; token: string }[] = [];
    const makeClient = (token: string) =>
      stubClient({
        listSessions: () =>
          new Promise((resolve, reject) => {
            checks.push({ answer: () => resolve([]), refuse: reject, token });
          }),
      });
    return { checks, makeClient };
  }
  const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

  afterEach(() => vi.useRealTimers());

  it("disables the button and takes the old error away while checking", async () => {
    const { checks, makeClient } = slowHost();
    render(<AppRoot makeClient={makeClient} />);
    submitToken("tok-alice");
    await act(async () => checks[0].refuse(new TypeError("Failed to fetch")));
    expect(screen.getByRole("alert")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(screen.getByRole("button", { name: "Logging in…" })).toBeDisabled();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("starts no second check while one is under way", () => {
    const { checks, makeClient } = slowHost();
    render(<AppRoot makeClient={makeClient} />);
    submitToken("tok-alice");

    fireEvent.submit(card().closest("form")!);

    expect(checks).toHaveLength(1);
  });

  it.each(["answers", "refuses the token"])(
    "gives up after 10 seconds, and ignores a host that %s later",
    async (late) => {
      vi.useFakeTimers();
      const { checks, makeClient } = slowHost();
      render(<AppRoot makeClient={makeClient} />);
      submitToken("tok-alice");

      await wait(9_999);
      expect(screen.getByRole("button", { name: "Logging in…" })).toBeDisabled();
      await wait(1);
      expect(screen.getByRole("alert")).toHaveTextContent("The host could not be reached.");
      expect(screen.getByRole("button", { name: "Log in" })).toBeEnabled();
      expect(card()).toHaveValue("tok-alice");

      await act(async () => {
        if (late === "answers") checks[0].answer();
        else checks[0].refuse(new ApiError(401));
      });
      expect(screen.getByRole("alert")).toHaveTextContent("The host could not be reached.");
      expect(screen.queryByLabelText("prompt")).not.toBeInTheDocument();
      expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
    },
  );

  it("does not let a late answer end the next check", async () => {
    vi.useFakeTimers();
    const { checks, makeClient } = slowHost();
    render(<AppRoot makeClient={makeClient} />);
    submitToken("tok-first");
    await wait(10_000);
    submitToken("tok-second");

    await act(async () => checks[0].answer());
    expect(screen.getByRole("button", { name: "Logging in…" })).toBeDisabled();
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();

    await act(async () => checks[1].answer());
    expect(sessionStorage.getItem(TOKEN_KEY)).toBe("tok-second");
  });

  it("drops the check, and its timer, when unmounted", async () => {
    vi.useFakeTimers();
    const { checks, makeClient } = slowHost();
    const { unmount } = render(<AppRoot makeClient={makeClient} />);
    submitToken("tok-alice");
    expect(vi.getTimerCount()).toBe(1);

    unmount();

    expect(vi.getTimerCount()).toBe(0);
    await act(async () => checks[0].answer());
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });
});
