import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getOwnThemes, setOwnThemes } from "./theme";
import { BUILTIN_THEMES, type Colors } from "./themeColors";
import { flushThemes, hasUnsavedThemes, keepTheme, syncOwnThemes } from "./themeSync";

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
    expect(await done).toBe(true);
    // The second name went out too, and only then left the queue.
    expect(fake.sent.filter((s) => s.startsWith("PUT"))).toHaveLength(2);
    expect(hasUnsavedThemes()).toBe(false);
  });
});
