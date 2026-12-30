import { describe, expect, it } from "vitest";
import {
  LARGE_PASTE_CHARS,
  isLargePaste,
  lineCount,
  pastedFile,
  pastedFileName,
} from "./pasteFile";

describe("pasteFile", () => {
  it("asks on a long paste or a many-line one, not a few sentences", () => {
    expect(isLargePaste("A sentence or two. Then another.")).toBe(false);
    expect(isLargePaste("x".repeat(LARGE_PASTE_CHARS))).toBe(true);
    expect(isLargePaste(Array(30).fill("a").join("\n"))).toBe(true);
    expect(isLargePaste(Array(29).fill("a").join("\r\n"))).toBe(false);
  });

  it("counts lines across line-ending styles", () => {
    expect(lineCount("")).toBe(0);
    expect(lineCount("a\r\nb\rc\nd")).toBe(4);
  });

  it("numbers names past the first", () => {
    expect(pastedFileName([])).toBe("Pasted text.txt");
    expect(pastedFileName(["Pasted text.txt"])).toBe("Pasted text 2.txt");
    expect(pastedFileName(["Pasted text.txt", "Pasted text 2.txt"])).toBe("Pasted text 3.txt");
  });

  it("makes a plain-text file of the paste", async () => {
    const f = pastedFile("hello", []);
    expect(f.type).toBe("text/plain");
    expect(await readText(f)).toBe("hello");
  });
});

// jsdom's File has no text(); FileReader it does have.
function readText(f: File): Promise<string> {
  return new Promise((resolve) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.readAsText(f);
  });
}
