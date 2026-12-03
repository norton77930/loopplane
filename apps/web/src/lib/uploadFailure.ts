import { ApiError } from "../api/client";

/** A translation key plus the values its sentence fills in. */
export interface UploadFailure {
  key: string;
  values: Record<string, string>;
}

/** 200000 -> "200 KB". Decimal units, because that is how the server counts its limit. */
export function formatBytes(bytes: number): string {
  const units: Array<[number, string]> = [
    [1_000_000_000, "GB"],
    [1_000_000, "MB"],
    [1_000, "KB"],
  ];
  for (const [size, unit] of units) {
    if (bytes >= size) return `${Number((bytes / size).toFixed(1))} ${unit}`;
  }
  return `${bytes} B`;
}

const LIMIT_FIELDS = ["max_bytes", "limit_bytes", "max_size", "limit"];

/** The limit the server reported in a 413 body, at the top or under `detail`; never a guess. */
function reportedLimit(body: unknown): number | undefined {
  if (typeof body !== "object" || body === null) return undefined;
  const record = body as Record<string, unknown>;
  for (const field of LIMIT_FIELDS) {
    const value = record[field];
    if (typeof value === "number" && Number.isFinite(value) && value > 0) return value;
  }
  return reportedLimit(record.detail);
}

/** Why an upload was rejected, as something a person can act on. */
export function uploadFailure(error: unknown): UploadFailure {
  if (!(error instanceof ApiError)) return { key: "attachment.failedNetwork", values: {} };
  if (error.status === 413) {
    const limit = reportedLimit(error.body);
    return limit === undefined
      ? { key: "attachment.tooLarge", values: {} }
      : { key: "attachment.tooLargeLimit", values: { limit: formatBytes(limit) } };
  }
  if (error.status === 401 || error.status === 403) return { key: "attachment.notAllowed", values: {} };
  if (error.status === 415) return { key: "attachment.unsupported", values: {} };
  return { key: "attachment.failedStatus", values: { status: String(error.status) } };
}
