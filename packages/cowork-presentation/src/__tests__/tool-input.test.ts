import { describe, expect, it } from "vitest";

import { MAX_VALUE_CHARS, describeToolInput } from "../toolInput";

function rowsOf(input: unknown) {
  const view = describeToolInput(input);
  if (view?.kind !== "rows") throw new Error("expected rows");
  return view.rows;
}

describe("describeToolInput", () => {
  it("keeps every key and a long value whole", () => {
    const body = "word ".repeat(400);
    const rows = rowsOf({ title: "t", audience: "a", body, tags: ["x"], overwrite: false });

    expect(rows.map((row) => row.key)).toEqual(["title", "audience", "body", "tags", "overwrite"]);
    expect(rows[2]).toEqual({ key: "body", value: body, omitted: 0 });
  });

  it("writes a nested value as indented JSON", () => {
    const rows = rowsOf({ meta: { a: 1, b: ["x", "y"] } });

    expect(rows[0]!.value).toBe(JSON.stringify({ a: 1, b: ["x", "y"] }, null, 2));
    expect(rows[0]!.value).toContain("\n");
  });

  it("cuts only a very large value and counts what it left out", () => {
    const huge = "z".repeat(MAX_VALUE_CHARS + 123);
    const rows = rowsOf({ small: "ok", huge });

    expect(rows[0]).toEqual({ key: "small", value: "ok", omitted: 0 });
    expect(rows[1]!.value).toBe("z".repeat(MAX_VALUE_CHARS));
    expect(rows[1]!.omitted).toBe(123);
  });

  it("does not cut a value of exactly the limit", () => {
    expect(rowsOf({ v: "z".repeat(MAX_VALUE_CHARS) })[0]!.omitted).toBe(0);
  });

  it("counts what a very large block of text leaves out", () => {
    const view = describeToolInput("w".repeat(MAX_VALUE_CHARS + 5));

    expect(view).toMatchObject({ kind: "text", omitted: 5 });
  });
});
