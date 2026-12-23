import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode, useState } from "react";

import { ApiError, type ApiClient } from "../api/client";
import { I18nProvider } from "../i18n/i18n";
import { Attachments, type Attachment } from "../components/Attachments";

/** The list lives in the parent, as in the app. `clear` empties it, `list` reads it. */
function mount(uploadFile: unknown) {
  let list: Attachment[] = [];
  let clear!: () => void;
  function Parent() {
    const [items, setItems] = useState<Attachment[]>([]);
    list = items;
    clear = () => setItems([]);
    return <Attachments client={{ uploadFile } as unknown as ApiClient} value={items} onChange={setItems} />;
  }
  render(
    <StrictMode>
      <I18nProvider>
        <Parent />
      </I18nProvider>
    </StrictMode>,
  );
  return { list: () => list, clear: () => act(() => clear()) };
}

describe("Attachments", () => {
  it("uploads an attached file and reports it done", async () => {
    const uploadFile = vi.fn().mockResolvedValue({ reference: "ref1", name: "notes.txt" });
    const { list } = mount(uploadFile);
    const file = new File(["hi"], "notes.txt", { type: "text/plain" });
    fireEvent.change(screen.getByLabelText("attach files"), { target: { files: [file] } });
    expect(await screen.findByText("notes.txt")).toBeInTheDocument();
    await waitFor(() =>
      expect(list()).toEqual([
        {
          id: expect.any(Number),
          name: "notes.txt",
          reference: "ref1",
          mediaType: "text/plain",
          status: "done",
        },
      ]),
    );
  });

  it("surfaces an upload error", async () => {
    const uploadFile = vi.fn().mockRejectedValue(new Error("nope"));
    mount(uploadFile);
    const file = new File(["x"], "bad.txt");
    fireEvent.change(screen.getByLabelText("attach files"), { target: { files: [file] } });
    // One phrase: "Failed: <reason>", not "error <reason>".
    expect(await screen.findByText("Failed:")).toBeInTheDocument();
    expect(screen.queryByText("error")).toBeNull();
  });

  async function rejectWith(error: unknown, locale?: string) {
    if (locale) localStorage.setItem("loopplane-locale", locale);
    const uploadFile = vi.fn().mockRejectedValue(error);
    mount(uploadFile);
    fireEvent.change(screen.getByLabelText(locale ? "上傳檔案" : "attach files"), {
      target: { files: [new File(["x"], "large-export.csv")] },
    });
    return screen.findByTestId("attachment-reason");
  }

  afterEach(() => localStorage.clear());

  it("says a file is too large and what the limit is", async () => {
    const reason = await rejectWith(new ApiError(413, { detail: "upload too large", max_bytes: 200000 }));

    expect(reason).toHaveTextContent("too large (limit 200 KB)");
    expect(screen.getByText("Failed:")).toBeInTheDocument();
  });

  it("does not make up a limit the server did not give", async () => {
    const reason = await rejectWith(new ApiError(413, { detail: "upload too large" }));

    expect(reason).toHaveTextContent(/^too large$/);
  });

  it("gives the status of any other rejection and says when the server was unreachable", async () => {
    expect(await rejectWith(new ApiError(500))).toHaveTextContent(/^server responded with HTTP 500$/);
  });

  it("gives the reason in Chinese", async () => {
    const reason = await rejectWith(new ApiError(413, { max_bytes: 200000 }), "zh-TW");

    expect(reason).toHaveTextContent("檔案太大（上限 200 KB）");
    expect(screen.getByText("失敗：")).toBeInTheDocument();
  });

  it("clears consumed attachments when the parent value is reset", async () => {
    const uploadFile = vi.fn().mockResolvedValue({ reference: "ref1", name: "notes.txt" });
    const { clear } = mount(uploadFile);
    const file = new File(["hi"], "notes.txt", { type: "text/plain" });

    fireEvent.change(screen.getByLabelText("attach files"), { target: { files: [file] } });
    expect(await screen.findByText("notes.txt")).toBeInTheDocument();

    clear();
    await waitFor(() => expect(screen.queryByText("notes.txt")).not.toBeInTheDocument());
  });

  it("does not revive an upload that resolves after the parent cleared it", async () => {
    let resolveUpload!: (result: { reference: string; name: string }) => void;
    const uploadFile = vi.fn().mockReturnValue(
      new Promise<{ reference: string; name: string }>((resolve) => {
        resolveUpload = resolve;
      }),
    );
    const { clear } = mount(uploadFile);
    const file = new File(["hi"], "slow.txt", { type: "text/plain" });

    fireEvent.change(screen.getByLabelText("attach files"), { target: { files: [file] } });
    expect(await screen.findByText("slow.txt")).toBeInTheDocument();
    clear();
    await waitFor(() => expect(screen.queryByText("slow.txt")).not.toBeInTheDocument());

    await act(async () => {
      resolveUpload({ reference: "slow-ref", name: "slow.txt" });
      await Promise.resolve();
    });
    expect(screen.queryByText("slow.txt")).not.toBeInTheDocument();
  });

  it.each(["while it uploads", "at the moment its upload ends"])(
    "keeps a file out that is removed %s",
    async (when) => {
      let resolveUpload!: (result: { reference: string; name: string }) => void;
      const uploadFile = vi.fn().mockReturnValue(
        new Promise<{ reference: string; name: string }>((resolve) => {
          resolveUpload = resolve;
        }),
      );
      const { list } = mount(uploadFile);
      fireEvent.change(screen.getByLabelText("attach files"), {
        target: { files: [new File(["x"], "slow.txt")] },
      });
      const remove = await screen.findByRole("button", { name: "Remove slow.txt" });

      if (when === "while it uploads") fireEvent.click(remove);
      await act(async () => {
        resolveUpload({ reference: "slow-ref", name: "slow.txt" });
        // The upload has ended, and the page has not been drawn again since.
        await Promise.resolve();
        await Promise.resolve();
        if (when !== "while it uploads") fireEvent.click(remove);
      });

      expect(list()).toEqual([]);
      expect(screen.queryByText("slow.txt")).not.toBeInTheDocument();
    },
  );

  it("removes the one file that was chosen, also when two have the same name", async () => {
    const uploadFile = vi
      .fn()
      .mockResolvedValueOnce({ reference: "first", name: "notes.txt" })
      .mockResolvedValueOnce({ reference: "second", name: "notes.txt" });
    const { list } = mount(uploadFile);
    fireEvent.change(screen.getByLabelText("attach files"), {
      target: { files: [new File(["1"], "notes.txt"), new File(["2"], "notes.txt")] },
    });
    await waitFor(() => expect(list().map((item) => item.reference)).toEqual(["first", "second"]));

    fireEvent.click(screen.getAllByRole("button", { name: "Remove notes.txt" })[1]!);

    expect(list().map((item) => item.reference)).toEqual(["first"]);
  });

  it("does not resurrect a cleared first file when a second selected file starts", async () => {
    let resolveFirst!: (result: { reference: string; name: string }) => void;
    const uploadFile = vi
      .fn()
      .mockReturnValueOnce(
        new Promise<{ reference: string; name: string }>((resolve) => {
          resolveFirst = resolve;
        }),
      )
      .mockResolvedValueOnce({ reference: "second-ref", name: "second.txt" });
    const { clear } = mount(uploadFile);

    fireEvent.change(screen.getByLabelText("attach files"), {
      target: {
        files: [new File(["1"], "first.txt"), new File(["2"], "second.txt")],
      },
    });
    expect(await screen.findByText("first.txt")).toBeInTheDocument();
    clear();

    await act(async () => {
      resolveFirst({ reference: "first-ref", name: "first.txt" });
      await Promise.resolve();
    });
    expect(await screen.findByText("second.txt")).toBeInTheDocument();
    expect(screen.queryByText("first.txt")).not.toBeInTheDocument();
  });
});
