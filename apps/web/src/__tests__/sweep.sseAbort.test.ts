import { ApiClient } from "../api/client";
import { streamEvents } from "../api/events";
import type { SessionTransport } from "../api/transport";
import { WebPresentationHost } from "../presentation-host";

const frame = '{"type":"assistant-output-increment","payload":{"text":"hi","turn_index":0}}';

/** A stream that stays open and records whether the consumer cancelled it. */
function openStream(chunks: string[]) {
  const enc = new TextEncoder();
  const cancelled = vi.fn();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(enc.encode(chunk));
    },
    cancel: cancelled,
  });
  return { body, cancelled };
}

describe("streamEvents", () => {
  it("cancels the reader when the consumer stops iterating early", async () => {
    const { body, cancelled } = openStream([`data: ${frame}\n\n`, `data: ${frame}\n\n`]);
    for await (const _event of streamEvents(body)) break;
    expect(cancelled).toHaveBeenCalledTimes(1);
  });
});

describe("subscribeProgress unsubscribe", () => {
  it("aborts the events fetch and reports no error", async () => {
    let seenSignal: AbortSignal | undefined;
    const fetchFn = vi.fn((_url: string, init?: RequestInit) => {
      seenSignal = init?.signal ?? undefined;
      const enc = new TextEncoder();
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(enc.encode(`data: ${frame}\n\n`));
          // Like a real fetch body: an abort errors the stream.
          init?.signal?.addEventListener("abort", () =>
            controller.error(new DOMException("aborted", "AbortError")),
          );
        },
      });
      return Promise.resolve(new Response(body, { status: 200 }));
    });
    const client = new ApiClient({ fetch: fetchFn as unknown as typeof fetch });
    const host = new WebPresentationHost({ client });

    const onEvent = vi.fn();
    const onError = vi.fn();
    const onComplete = vi.fn();
    const unsubscribe = host.subscribeProgress("s1", onEvent, onError, onComplete);
    await vi.waitFor(() => expect(onEvent).toHaveBeenCalledTimes(1));
    expect(seenSignal).toBeDefined();
    expect(seenSignal?.aborted).toBe(false);

    unsubscribe();
    expect(seenSignal?.aborted).toBe(true);

    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(onError).not.toHaveBeenCalled();
    expect(onComplete).not.toHaveBeenCalled();
  });

  it("passes a signal through a custom transport and aborts it", async () => {
    let seen: AbortSignal | undefined;
    const transport = {
      mode: "rest_sse",
      streamSession: async function* (_id: string, signal?: AbortSignal) {
        seen = signal;
        await new Promise((resolve) => signal?.addEventListener("abort", resolve));
      },
    } as unknown as SessionTransport;
    const host = new WebPresentationHost({ client: new ApiClient(), transport });
    const onError = vi.fn();
    const unsubscribe = host.subscribeProgress("s1", () => undefined, onError);
    await vi.waitFor(() => expect(seen).toBeDefined());
    unsubscribe();
    expect(seen?.aborted).toBe(true);
    expect(onError).not.toHaveBeenCalled();
  });
});
