import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getOwnThemes, setOwnThemes } from "./theme";
import { BUILTIN_THEMES, type Colors } from "./themeColors";
import {
  flushThemes,
  hasUnsavedThemes,
  keepTheme,
  retryThemesWhenBack,
  syncOwnThemes,
} from "./themeSync";

const DARK = BUILTIN_THEMES[0]?.colors as Colors;
const theme = (id: string, name = id) => ({ id, name, colors: DARK });

function box(themes: { id: string; name: string; colors: Colors }[]) {
  let release: (() => void) | null = null;
  const sent: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const method = init?.method ?? "GET";
      sent.push(`${method} ${String(input)}`);
      if (method === "PUT" && release === null) {
        await new Promise<void>((r) => {
          release = r;
        });
      }
      return new Response(JSON.stringify({ themes }), {
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return { sent, release: () => (release as (() => void) | null)?.() };
}

beforeEach(() => localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("themeSync", () => {
  it("lays unsent writes over the box's list: a save stays, a delete stays gone", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: () => {} }));
    setOwnThemes([theme("mine-a"), theme("mine-b")]);
    localStorage.setItem(
      "jbrain.themes.pending",
      JSON.stringify({ "mine-b": null, "mine-c": theme("mine-c"), "mine-x": { bad: 1 } }),
    );
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (_input, init) =>
        (init?.method ?? "GET") === "GET"
          ? new Response(JSON.stringify({ themes: [theme("mine-a", "A2"), theme("mine-b")] }), {
              headers: { "Content-Type": "application/json" },
            })
          : new Response("{}", { status: 503 }),
      ),
    );
    await syncOwnThemes();
    expect(getOwnThemes().map((t) => `${t.id}:${t.name}`)).toEqual(["mine-a:A2", "mine-c:mine-c"]);
    expect(hasUnsavedThemes()).toBe(true);
  });

  it("a change made while its write is out stays queued", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: () => {} }));
    const fake = box([]);
    keepTheme("mine-a", theme("mine-a", "First"));
    const done = flushThemes();
    await vi.waitFor(() => expect(fake.sent).toContain("PUT /api/themes/mine-a"));
    keepTheme("mine-a", theme("mine-a", "Second"));
    fake.release();
    expect(await done).toEqual({ ok: true, refused: null });
    // The second name went out too, and only then left the queue.
    expect(fake.sent.filter((s) => s.startsWith("PUT"))).toHaveLength(2);
    expect(hasUnsavedThemes()).toBe(false);
  });

  it("drops a write the box refuses for good, so it can't hold up the rest", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: () => {} }));
    const sent: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        sent.push(`${init?.method} ${String(input)}`);
        return String(input).endsWith("mine-full")
          ? new Response(JSON.stringify({ detail: "at most 50 themes" }), { status: 409 })
          : new Response(JSON.stringify({ themes: [] }), {
              headers: { "Content-Type": "application/json" },
            });
      }),
    );
    keepTheme("mine-full", theme("mine-full"));
    keepTheme("mine-b", null);
    expect(await flushThemes()).toEqual({ ok: true, refused: "at most 50 themes" });
    expect(sent).toEqual(["PUT /api/themes/mine-full", "DELETE /api/themes/mine-b"]);
    expect(hasUnsavedThemes()).toBe(false);
  });

  it("keeps a write the box couldn't take, and sends it when the phone is back online", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: () => {} }));
    let down = true;
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () =>
        down
          ? new Response("{}", { status: 503 })
          : new Response(JSON.stringify({ themes: [] }), {
              headers: { "Content-Type": "application/json" },
            }),
      ),
    );
    keepTheme("mine-a", theme("mine-a"));
    expect((await flushThemes()).ok).toBe(false);
    expect(hasUnsavedThemes()).toBe(true);
    const stop = retryThemesWhenBack();
    down = false;
    window.dispatchEvent(new Event("online"));
    await vi.waitFor(() => expect(hasUnsavedThemes()).toBe(false));
    stop();
  });

  it("keeps the box's pictures under a pending save made from an older copy", async () => {
    const bg = { dim: 40, idea: "", count: 4, nightly: false };
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (_input, init) =>
        (init?.method ?? "GET") === "GET"
          ? new Response(
              JSON.stringify({
                themes: [{ ...theme("mine-a"), background: { ...bg, images: ["p2", "p3"] } }],
              }),
              { headers: { "Content-Type": "application/json" } },
            )
          : new Response(JSON.stringify({ detail: "down" }), { status: 503 }),
      ),
    );
    keepTheme("mine-a", { ...theme("mine-a"), background: { ...bg, dim: 80, images: ["p1"] } });
    const [got] = await syncOwnThemes();
    expect(got?.background).toEqual({ ...bg, dim: 80, images: ["p2", "p3"] });
    expect(hasUnsavedThemes()).toBe(true);
  });
});
