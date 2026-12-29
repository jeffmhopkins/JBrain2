import { describe, expect, it } from "vitest";
import { openedPages, pageKey } from "./openedPages";

describe("openedPages", () => {
  it("counts a page read under a slightly different address as the same page", () => {
    expect(pageKey("https://Example.org/a/#top")).toBe(pageKey("https://example.org/a"));
    expect(pageKey("http://www.example.org/a")).toBe(pageKey("https://example.org/a"));
    expect(pageKey("https://example.org/a?x=1")).not.toBe(pageKey("https://example.org/a"));
    expect(pageKey("not a url ")).toBe("not a url");
  });

  it("holds only the pages a tool read", () => {
    const opened = openedPages([
      { webSources: [{ url: "https://a.example/x", title: "", read: false }] },
      { webSources: [{ url: "https://a.example/x/", title: "", read: true }] },
      { webSources: [{ url: "https://b.example/y", title: "" }] },
      {},
    ]);
    expect([...opened]).toEqual([pageKey("https://a.example/x")]);
  });

  it("counts the address a working web_fetch was sent to, whatever it redirected to", () => {
    const fetched = {
      name: "web_fetch",
      args: { url: "http://old.example/a" },
      webSources: [{ url: "https://new.example/a", title: "", read: true }],
    };
    expect(openedPages([{ ...fetched, ok: true }]).has(pageKey("http://old.example/a"))).toBe(true);
    expect(openedPages([{ ...fetched, ok: false }]).has(pageKey("http://old.example/a"))).toBe(
      false,
    );
    // A paywall or a 404 is an ordinary result: the call is ok, but no page was read.
    const blocked = { ...fetched, ok: true, webSources: [] };
    expect(openedPages([blocked]).has(pageKey("http://old.example/a"))).toBe(false);
  });
});
