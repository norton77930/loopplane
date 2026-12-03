import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ApiError, type ApiClient } from "../api/client";
import { I18nProvider } from "../i18n/i18n";
import { Attachments } from "../components/Attachments";

describe("Attachments", () => {
  it("uploads an attached file and reports it done", async () => {
    const uploadFile = vi.fn().mockResolvedValue({ reference: "ref1", name: "notes.txt" });
    const onChange = vi.fn();
    const client = { uploadFile } as unknown as ApiClient;
    render(<Attachments client={client} onChange={onChange} />);
    const file = new File(["hi"], "notes.txt", { type: "text/plain" });
    fireEvent.change(screen.getByLabelText("attach files"), { target: { files: [file] } });
    expect(await screen.findByText("notes.txt")).toBeInTheDocument();
    await waitFor(() =>
      expect(onChange).toHaveBeenCalledWith([
        {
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
    const client = { uploadFile } as unknown as ApiClient;
    render(<Attachments client={client} onChange={() => undefined} />);
    const file = new File(["x"], "bad.txt");
    fireEvent.change(screen.getByLabelText("attach files"), { target: { files: [file] } });
    // One phrase: "Failed: <reason>", not "error <reason>".
    expect(await screen.findByText("Failed:")).toBeInTheDocument();
    expect(screen.queryByText("error")).toBeNull();
  });

  async function rejectWith(error: unknown, locale?: string) {
    if (locale) localStorage.setItem("loopplane-locale", locale);
    const uploadFile = vi.fn().mockRejectedValue(error);
    const client = { uploadFile } as unknown as ApiClient;
    render(
      <I18nProvider>
        <Attachments client={client} onChange={() => undefined} />
      </I18nProvider>,
    );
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
    const client = { uploadFile } as unknown as ApiClient;
    const { rerender } = render(
      <Attachments client={client} value={[]} onChange={() => undefined} />,
    );
    const file = new File(["hi"], "notes.txt", { type: "text/plain" });

    fireEvent.change(screen.getByLabelText("attach files"), { target: { files: [file] } });
    expect(await screen.findByText("notes.txt")).toBeInTheDocument();

    rerender(<Attachments client={client} value={[]} onChange={() => undefined} />);
    await waitFor(() => expect(screen.queryByText("notes.txt")).not.toBeInTheDocument());
  });

  it("does not revive an upload that resolves after the parent cleared it", async () => {
    let resolveUpload!: (result: { reference: string; name: string }) => void;
    const uploadFile = vi.fn().mockReturnValue(
      new Promise<{ reference: string; name: string }>((resolve) => {
        resolveUpload = resolve;
      }),
    );
    const client = { uploadFile } as unknown as ApiClient;
    const { rerender } = render(
      <Attachments client={client} value={[]} onChange={() => undefined} />,
    );
    const file = new File(["hi"], "slow.txt", { type: "text/plain" });

    fireEvent.change(screen.getByLabelText("attach files"), { target: { files: [file] } });
    expect(await screen.findByText("slow.txt")).toBeInTheDocument();
    rerender(<Attachments client={client} value={[]} onChange={() => undefined} />);
    await waitFor(() => expect(screen.queryByText("slow.txt")).not.toBeInTheDocument());

    await act(async () => {
      resolveUpload({ reference: "slow-ref", name: "slow.txt" });
      await Promise.resolve();
    });
    expect(screen.queryByText("slow.txt")).not.toBeInTheDocument();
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
    const client = { uploadFile } as unknown as ApiClient;
    const { rerender } = render(
      <Attachments client={client} value={[]} onChange={() => undefined} />,
    );

    fireEvent.change(screen.getByLabelText("attach files"), {
      target: {
        files: [new File(["1"], "first.txt"), new File(["2"], "second.txt")],
      },
    });
    expect(await screen.findByText("first.txt")).toBeInTheDocument();
    rerender(<Attachments client={client} value={[]} onChange={() => undefined} />);

    await act(async () => {
      resolveFirst({ reference: "first-ref", name: "first.txt" });
      await Promise.resolve();
    });
    expect(await screen.findByText("second.txt")).toBeInTheDocument();
    expect(screen.queryByText("first.txt")).not.toBeInTheDocument();
  });
});
