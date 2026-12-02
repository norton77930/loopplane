import { afterEach, expect, test, vi } from "vitest";

import { ApiClient } from "../api/client";

afterEach(() => {
  vi.unstubAllGlobals();
});

// Browsers reject `fetch` called with a receiver other than the window
// ("Illegal invocation"); Node's fetch does not, so only a strict stub shows it.
test("the default fetch is never called as a method of the client", async () => {
  const strictFetch = vi.fn(function (this: unknown) {
    if (this !== undefined && this !== globalThis) {
      throw new TypeError("Failed to execute 'fetch' on 'Window': Illegal invocation");
    }
    return Promise.resolve(new Response("[]", { status: 200 }));
  });
  vi.stubGlobal("fetch", strictFetch);

  const client = new ApiClient({ authHeader: "Bearer t" });

  await expect(client.inspectTools()).resolves.toEqual([]);
  expect(strictFetch).toHaveBeenCalledTimes(1);
});
