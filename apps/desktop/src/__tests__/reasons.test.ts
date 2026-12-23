import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { REASON_MATCHERS, reasonId, translateReason } from "../reasons";

interface Sample {
  id: string;
  kind: string;
  text: string;
  /** What the English window shows when it is not the runtime's sentence as written (#32). */
  en?: string;
  parts: Record<string, string>;
  zh: string;
}

// Not `new URL("<path>", import.meta.url)`: Vite rewrites that into a data URL.
const HERE = dirname(fileURLToPath(import.meta.url));
const SAMPLES = (
  JSON.parse(readFileSync(join(HERE, "fixtures", "runtime-reasons.json"), "utf8")) as {
    samples: Sample[];
  }
).samples;

describe("reason translation (096 T011, research R2)", () => {
  it("holds one sample per matcher and one matcher per sample", () => {
    expect(SAMPLES.length).toBeGreaterThan(0);
    expect(REASON_MATCHERS.map((matcher) => matcher.id).sort()).toEqual(SAMPLES.map((sample) => sample.id).sort());
  });

  it.each(SAMPLES.map((sample) => [sample.id, sample] as const))(
    "translates the sample %s to its sentence and keeps what it carries",
    (_id, sample) => {
      expect(translateReason(sample.text, "zh-TW")).toBe(sample.zh);
      for (const part of Object.values(sample.parts)) {
        expect(translateReason(sample.text, "zh-TW")).toContain(part);
      }
    },
  );

  it.each(SAMPLES.map((sample) => [sample.id, sample] as const))(
    "returns the sample %s as written in English",
    (_id, sample) => {
      expect(translateReason(sample.text, "en")).toBe(sample.en ?? sample.text);
    },
  );

  it("calls a bound directory a folder in both languages, never a workspace (#32)", () => {
    for (const sample of SAMPLES) {
      for (const shown of [translateReason(sample.text, "en"), translateReason(sample.text, "zh-TW")]) {
        expect(shown).not.toMatch(/workspace|工作區|工作資料夾|工作目錄/i);
      }
    }
    expect(translateReason("This tool needs a workspace folder bound to the conversation.", "en")).toBe(
      "This tool needs a folder bound to the conversation.",
    );
  });

  it.each([
    ["spaces", "notes/my plan v2.txt"],
    ["non-ASCII letters", "筆記/été café.txt"],
    ["a drive prefix", "C:\\data\\My Documents\\a.txt"],
    ["a replacement pattern", "docs/$&-$1-$$.txt"],
    ["a colon and brackets", "a:b/[x] (1).txt"],
  ])("keeps a path with %s unchanged", (_label, path) => {
    for (const verb of ["read", "write", "edit"]) {
      const zh = translateReason(`cannot ${verb} ${path}: no such file or directory`, "zh-TW");
      expect(zh).toContain(path);
      expect(zh).not.toContain("cannot");
    }
    for (const verb of ["write", "edit"]) {
      const zh = translateReason(`stale ${verb} rejected: ${path} changed since it was last read in this session`, "zh-TW");
      expect(zh).toContain(path);
      expect(zh).not.toContain("stale");
    }
  });

  it("translates a refusal with the tool name the runtime puts in quotes, and one without", () => {
    // The workspace rules' `ask` words it as the Python repr of the tool name.
    expect(translateReason("'write_file' denied by reviewer", "zh-TW")).toBe("你已拒絕這個操作。");
    expect(translateReason("'edit_file' denied by reviewer", "zh-TW")).toBe("你已拒絕這個操作。");
    expect(translateReason("denied by reviewer", "zh-TW")).toBe("你已拒絕這個操作。");
    expect(translateReason("'write_file' denied by reviewer", "en")).toBe("'write_file' denied by reviewer");
  });

  it("translates a missing reviewer with the quoted tool name, and one without", () => {
    expect(translateReason("no reviewer available to approve 'write_file'", "zh-TW")).toBe("目前沒有人可以核准。");
    expect(translateReason("no reviewer available", "zh-TW")).toBe("目前沒有人可以核准。");
  });

  it("does not translate a refusal sentence that only contains the quoted form", () => {
    const longer = "the model said: 'write_file' denied by reviewer";
    expect(translateReason(longer, "zh-TW")).toBe(longer);
    expect(translateReason("'' denied by reviewer", "zh-TW")).toBe("'' denied by reviewer");
  });

  it("keeps the seconds of a time limit as the runtime wrote them", () => {
    // The gateway writes a float: its default limit reads "60.0s".
    expect(translateReason("read_file exceeded its 60.0s execution time limit", "zh-TW")).toBe(
      "read_file 超過 60.0 秒的執行時間限制。",
    );
    expect(translateReason("read_file exceeded its 5s execution time limit", "zh-TW")).toBe(
      "read_file 超過 5 秒的執行時間限制。",
    );
  });

  it("returns a reason it does not know as written", () => {
    for (const unknown of [
      "cannot read a.txt: permission denied",
      "old_string not found in a.txt",
      "something nobody wrote a matcher for",
      "",
    ]) {
      expect(translateReason(unknown, "zh-TW")).toBe(unknown);
    }
  });

  it("does not translate a known sentence that only appears inside a longer one", () => {
    // Matchers are anchored: a longer text that merely contains one is not that reason.
    const longer = "the model said: denied by reviewer, then went on";
    expect(translateReason(longer, "zh-TW")).toBe(longer);
    expect(translateReason("xx cannot read a.txt: no such file or directory", "zh-TW")).toBe(
      "xx cannot read a.txt: no such file or directory",
    );
  });

  it("returns every reason as written in English", () => {
    expect(translateReason("path resolves outside the working scope", "en")).toBe(
      "path resolves outside the working scope",
    );
    expect(translateReason("anything else", "en")).toBe("anything else");
  });

  it("does not tell the person that a reviewer disconnected when a wait for their answer was cancelled (#33)", () => {
    expect(translateReason("reviewer disconnected", "en")).toBe("Cancelled while waiting for your answer.");
    // The runtime's own sentence is what the matcher, and so the "Cancelled" state, goes by.
    expect(reasonId("reviewer disconnected")).toBe("cancelled-waiting");
  });
});
