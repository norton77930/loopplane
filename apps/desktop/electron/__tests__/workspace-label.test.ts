/**
 * Folder label from the chosen path (096 T026, FR-014 / FR-015).
 */

import { describe, expect, it } from "vitest";

import { workspaceLabel } from "../workspace-label";

describe("workspaceLabel", () => {
  it("uses the last part of a Windows path", () => {
    expect(workspaceLabel("C:\\Users\\someone\\notes-demo", [])).toBe(
      "notes-demo",
    );
  });

  it("uses the last part of a POSIX path", () => {
    expect(workspaceLabel("/home/someone/notes-demo", [])).toBe("notes-demo");
  });

  it("ignores a trailing separator of either style", () => {
    expect(workspaceLabel("C:\\Users\\someone\\notes-demo\\", [])).toBe(
      "notes-demo",
    );
    expect(workspaceLabel("/home/someone/notes-demo/", [])).toBe("notes-demo");
    expect(workspaceLabel("/home/someone/notes-demo//", [])).toBe(
      "notes-demo",
    );
  });

  it("gives the drive for a drive root", () => {
    expect(workspaceLabel("D:\\", [])).toBe("D:");
    expect(workspaceLabel("D:", [])).toBe("D:");
    expect(workspaceLabel("d:/", [])).toBe("d:");
  });

  it("gives / for a POSIX root", () => {
    expect(workspaceLabel("/", [])).toBe("/");
  });

  it("uses the share name of a network path", () => {
    expect(workspaceLabel("\\\\server\\share\\team", [])).toBe("team");
    expect(workspaceLabel("\\\\server\\share\\", [])).toBe("share");
  });

  it("adds (2) when the name is in use, then (3) when (2) is in use too", () => {
    expect(workspaceLabel("/a/notes-demo", ["notes-demo"])).toBe(
      "notes-demo (2)",
    );
    expect(
      workspaceLabel("/b/notes-demo", ["notes-demo", "notes-demo (2)"]),
    ).toBe("notes-demo (3)");
    expect(workspaceLabel("/b/notes-demo", ["other"])).toBe("notes-demo");
  });

  it("numbers a drive root that is in use", () => {
    expect(workspaceLabel("D:\\", ["D:"])).toBe("D: (2)");
  });

  // The sidecar stores the label after Python's `str.strip()`, so the name is
  // checked for use as it will be stored (review I3).
  it("trims the last part before checking whether it is in use", () => {
    expect(workspaceLabel("/b/notes ", [])).toBe("notes");
    expect(workspaceLabel("/b/notes ", ["notes"])).toBe("notes (2)");
    expect(workspaceLabel("C:\\b\\\tnotes\u3000\\", ["notes"])).toBe(
      "notes (2)",
    );
  });

  it("trims what Python's strip() trims, and nothing else", () => {
    expect(workspaceLabel("/b/\x1fnotes\x85", [])).toBe("notes");
    expect(workspaceLabel("/b/\ufeffnotes", [])).toBe("\ufeffnotes");
  });

  it("gives the generic name, numbered, for a whitespace-only last part", () => {
    expect(workspaceLabel("/a/   ", [])).toBe("Workspace");
    expect(workspaceLabel("/a/   ", ["Workspace"])).toBe("Workspace (2)");
    expect(workspaceLabel("C:\\a\\ \\", ["Workspace", "Workspace (2)"])).toBe(
      "Workspace (3)",
    );
  });

  it("never returns a path separator inside the label", () => {
    const paths = [
      "C:\\a\\b\\c",
      "C:\\a\\b\\c\\",
      "/a/b/c",
      "/a/b/c/",
      "D:\\",
      "/",
      "\\\\server\\share\\team",
      "C:\\\\SyntheticPrivateRoot\\\\docs",
    ];
    for (const p of paths) {
      const label = workspaceLabel(p, []);
      if (label !== "/") {
        expect(label).not.toMatch(/[\\/]/);
      }
      expect(label.length).toBeGreaterThan(0);
    }
  });
});
