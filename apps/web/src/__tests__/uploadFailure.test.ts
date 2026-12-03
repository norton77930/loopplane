import { describe, expect, it } from "vitest";

import { ApiError } from "../api/client";
import { formatBytes, uploadFailure } from "../lib/uploadFailure";

describe("formatBytes", () => {
  it.each([
    [999, "999 B"],
    [200000, "200 KB"],
    [1500, "1.5 KB"],
    [5_000_000, "5 MB"],
    [10_485_760, "10.5 MB"],
  ])("writes %d as %s", (bytes, text) => {
    expect(formatBytes(bytes)).toBe(text);
  });
});

describe("uploadFailure", () => {
  it("says too large, with the limit when the server gave one", () => {
    expect(uploadFailure(new ApiError(413, { detail: "upload too large", max_bytes: 200000 }))).toEqual({
      key: "attachment.tooLargeLimit",
      values: { limit: "200 KB" },
    });
  });

  it("finds the limit under the other usual names, also inside detail", () => {
    expect(uploadFailure(new ApiError(413, { limit_bytes: 1000 })).values).toEqual({ limit: "1 KB" });
    expect(uploadFailure(new ApiError(413, { detail: { max_bytes: 2000 } })).values).toEqual({ limit: "2 KB" });
  });

  it("does not invent a limit", () => {
    expect(uploadFailure(new ApiError(413))).toEqual({ key: "attachment.tooLarge", values: {} });
    expect(uploadFailure(new ApiError(413, { detail: "upload too large" })).key).toBe("attachment.tooLarge");
    expect(uploadFailure(new ApiError(413, { max_bytes: 0 })).key).toBe("attachment.tooLarge");
    expect(uploadFailure(new ApiError(413, { max_bytes: "lots" })).key).toBe("attachment.tooLarge");
  });

  it("names the other failures it can tell apart", () => {
    expect(uploadFailure(new ApiError(401)).key).toBe("attachment.notAllowed");
    expect(uploadFailure(new ApiError(403)).key).toBe("attachment.notAllowed");
    expect(uploadFailure(new ApiError(415)).key).toBe("attachment.unsupported");
    expect(uploadFailure(new ApiError(500))).toEqual({ key: "attachment.failedStatus", values: { status: "500" } });
    expect(uploadFailure(new TypeError("Failed to fetch")).key).toBe("attachment.failedNetwork");
  });
});
