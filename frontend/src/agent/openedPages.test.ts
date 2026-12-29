import { describe, expect, it } from "vitest";
import { openedPages, pageKey } from "./openedPages";

describe("openedPages", () => {
  it("counts a page read under a slightly different address as the same page", () => {
    expect(pageKey("https://Example.org/a/#top")).toBe(pageKey("https://example.org/a"));
    expect(pageKey("https://example.org/a?x=1")).not.toBe(pageKey("https://example.org/a"));
    expect(pageKey("not a url ")).toBe("not a url");
  });

  it("holds only the pages a tool of the turn read", () => {
    const opened = openedPages([
      { webSources: [{ url: "https://a.example/x", title: "", read: false }] },
      { webSources: [{ url: "https://a.example/x/", title: "", read: true }] },
      { webSources: [{ url: "https://b.example/y", title: "" }] },
      {},
    ]);
    expect([...opened]).toEqual([pageKey("https://a.example/x")]);
  });
});
