import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getOwnThemes, setOwnThemes, setThemePref } from "../theme";
import { BUILTIN_THEMES, type Background, type Colors, type Theme } from "../themeColors";
import { ThemeEditor } from "./ThemeEditor";

const DARK = BUILTIN_THEMES[0]?.colors as Colors;
const PIC = (n: number) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`;

interface Job {
  id: string;
  theme_id: string;
  count: number;
  made: number;
  failed: number;
  state: string;
  error: string;
  nightly: boolean;
}

/** The box's /api/themes, backgrounds included, as far as these tests need it. */
function box(initial: Theme[], opts: { available?: boolean } = {}) {
  const state = { themes: initial.map((t) => structuredClone(t)), jobs: [] as Job[] };
  const calls: { method: string; path: string; body?: unknown }[] = [];
  const json = (v: unknown, status = 200) =>
    new Response(JSON.stringify(v), { status, headers: { "Content-Type": "application/json" } });
  const list = () => json({ themes: state.themes });
  const find = (id: string) => state.themes.find((t) => t.id === id);
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const url = String(input);
      const path = url.split("?")[0] as string;
      const method = init?.method ?? "GET";
      const body =
        typeof init?.body === "string"
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : init?.body;
      calls.push({ method, path: url, body });
      if (path === "/api/themes" && method === "GET") return list();
      if (path === "/api/themes/backgrounds/jobs")
        return json({ available: opts.available ?? true, jobs: state.jobs });
      let m = path.match(/^\/api\/themes\/([^/]+)$/);
      if (m && method === "PUT") {
        const id = m[1] as string;
        const b = body as Omit<Theme, "id">;
        const old = find(id);
        const background = b.background
          ? { ...b.background, images: old?.background?.images ?? [] }
          : old?.background?.images.length
            ? old.background
            : undefined;
        const theme = { id, name: b.name, colors: b.colors, ...(background ? { background } : {}) };
        state.themes = old
          ? state.themes.map((t) => (t.id === id ? theme : t))
          : [...state.themes, theme];
        return list();
      }
      m = path.match(/^\/api\/themes\/([^/]+)\/background\/generate$/);
      if (m) {
        const b = body as { count: number };
        state.jobs.push({
          id: "j1",
          theme_id: m[1] as string,
          count: b.count,
          made: 0,
          failed: 0,
          state: "waiting",
          error: "",
          nightly: false,
        });
        return json({ available: true, jobs: state.jobs }, 202);
      }
      if (path.endsWith("/background/series")) {
        const q = new URL(url, "http://x").searchParams;
        const n = Number(q.get("count"));
        const vary = q.get("vary");
        return json({
          takes: Array.from({ length: n }, (_, i) => ({
            label: `${vary} ${i + 1}`,
            hue: vary === "look" ? null : i * 30,
          })),
        });
      }
      if (path.endsWith("/background/ideas"))
        return json({ ideas: ["Dunes at blue hour", "Moss on stone, morning fog"] });
      m = path.match(/^\/api\/themes\/([^/]+)\/background\/([^/]+)\/idea$/);
      if (m) return json({ idea: m[2] === PIC(2) ? null : "Misty mountains at dusk" });
      m = path.match(/^\/api\/themes\/([^/]+)\/background\/photo$/);
      if (m) {
        find(m[1] as string)?.background?.images.push(PIC(99));
        return json({ id: PIC(99) });
      }
      m = path.match(/^\/api\/themes\/([^/]+)\/background\/([^/]+)$/);
      if (m && method === "DELETE") {
        const bg = find(m[1] as string)?.background;
        if (bg) bg.images = bg.images.filter((i) => i !== m?.[2]);
        return list();
      }
      m = path.match(/^\/api\/themes\/([^/]+)\/background$/);
      if (m && method === "DELETE") {
        const id = m[1] as string;
        state.themes = state.themes.map((t) =>
          t.id === id ? { id: t.id, name: t.name, colors: t.colors } : t,
        );
        return list();
      }
      return json({ detail: "no" }, 500);
    }),
  );
  return { state, calls };
}

function mine(background?: Partial<Background>): Theme {
  return {
    id: "mine-a",
    name: "Night",
    colors: { ...DARK },
    ...(background
      ? {
          background: {
            dim: 55,
            idea: "",
            count: 4,
            nightly: false,
            images: [],
            ...background,
          },
        }
      : {}),
  };
}

function openBackground() {
  fireEvent.click(screen.getByRole("button", { name: /^Background picture/ }));
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  vi.stubGlobal("screen", { width: 412, height: 915 });
  vi.stubGlobal("devicePixelRatio", 2.625);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("ThemeBackground", () => {
  it("asks for a copy of a built-in theme before it can carry pictures", () => {
    box([]);
    setThemePref("midnight");
    render(<ThemeEditor onLabel={() => {}} />);
    openBackground();
    expect(screen.getByText(/Midnight is built in/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Make a copy" }));
    expect(screen.getByLabelText("Name the new theme")).toHaveValue("Midnight (mine)");
  });

  it("saves the darkness and the phone's size, never the pictures", async () => {
    const { calls } = box([mine({ images: [PIC(1), PIC(2)] })]);
    setOwnThemes([mine({ images: [PIC(1), PIC(2)] })]);
    setThemePref("mine-a");
    render(<ThemeEditor onLabel={() => {}} />);
    expect(screen.getByRole("button", { name: /^Background picture/ })).toHaveTextContent(
      "2 pictures, a new one each conversation · 55% dark",
    );
    openBackground();
    const slider = screen.getByRole("slider", { name: "Darkness" });
    fireEvent.change(slider, { target: { value: "70" } });
    expect(screen.getByText("70%")).toBeInTheDocument();
    fireEvent.pointerUp(slider, { currentTarget: { value: "70" } });
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true), {
      timeout: 2000,
    });
    const put = calls.find((c) => c.method === "PUT")?.body as { background: Background };
    expect(put.background.dim).toBe(70);
    expect(put.background.size).toEqual({ w: 1082, h: 2402 });
    expect(put.background.images).toBeUndefined();
    expect(getOwnThemes()[0]?.background?.images).toEqual([PIC(1), PIC(2)]);
  });

  it("makes a set on the box and fills the grid in as pictures land", async () => {
    const { state, calls } = box([mine({ dim: 40 })]);
    setOwnThemes([mine({ dim: 40 })]);
    setThemePref("mine-a");
    render(<ThemeEditor onLabel={() => {}} />);
    openBackground();
    fireEvent.click(await screen.findByRole("button", { name: /Generate/ }));
    fireEvent.change(screen.getByLabelText("Idea"), { target: { value: "  tide   pools " } });
    fireEvent.click(screen.getByRole("button", { name: "10" }));
    expect(screen.getByText(/1082 × 2402/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Generate" }).at(-1) as HTMLElement);
    await waitFor(() =>
      expect(calls.some((c) => c.path.endsWith("/background/generate"))).toBe(true),
    );
    const gen = calls.find((c) => c.path.endsWith("/background/generate"))?.body;
    expect(gen).toEqual({
      idea: "tide pools",
      count: 10,
      size: { w: 1082, h: 2402 },
      vary: "color",
      palette: "wheel",
    });
    expect(
      await screen.findByRole("button", { name: /^Background picture Making 1 of 10/ }),
    ).toBeInTheDocument();
    // The idea is kept on the theme, for the next set and the nightly run.
    expect(getOwnThemes()[0]?.background?.idea).toBe("tide pools");

    // Two land on the box; the next look reads them back.
    const theme = state.themes[0] as Theme;
    (theme.background as Background).images.push(PIC(1), PIC(2));
    Object.assign(state.jobs[0] as Job, { made: 2, state: "making" });
    await waitFor(
      () => expect(screen.getAllByRole("button", { name: /^Remove picture/ })).toHaveLength(2),
      { timeout: 6000 },
    );
    expect(screen.getByRole("button", { name: /Making 3 of 10/ })).toBeInTheDocument();
  }, 10000);

  it("removes one picture, adds a photo, and takes the whole background away", async () => {
    const { calls } = box([mine({ images: [PIC(1), PIC(2)] })]);
    setOwnThemes([mine({ images: [PIC(1), PIC(2)] })]);
    setThemePref("mine-a");
    render(<ThemeEditor onLabel={() => {}} />);
    openBackground();
    fireEvent.click(screen.getByRole("button", { name: "Remove picture 1" }));
    await waitFor(() => expect(getOwnThemes()[0]?.background?.images).toEqual([PIC(2)]));
    expect(calls.some((c) => c.method === "DELETE" && c.path.endsWith(PIC(1)))).toBe(true);

    const file = new File([new Uint8Array([0xff, 0xd8])], "me.jpg", { type: "image/jpeg" });
    fireEvent.change(screen.getByLabelText("Add a photo"), { target: { files: [file] } });
    await waitFor(() => expect(getOwnThemes()[0]?.background?.images).toEqual([PIC(2), PIC(99)]));
    expect(calls.find((c) => c.path.includes("/background/photo"))?.path).toContain(
      "?w=1082&h=2402",
    );

    fireEvent.click(screen.getByRole("button", { name: "Remove the background" }));
    fireEvent.click(screen.getByRole("button", { name: "Tap again to remove every picture" }));
    await waitFor(() => expect(getOwnThemes()[0]?.background).toBeUndefined());
  });

  it("turns on a fresh set every night, with how many", async () => {
    const { calls } = box([mine({ idea: "deserts", images: [PIC(1)] })]);
    setOwnThemes([mine({ idea: "deserts", images: [PIC(1)] })]);
    setThemePref("mine-a");
    render(<ThemeEditor onLabel={() => {}} />);
    openBackground();
    fireEvent.click(screen.getByRole("switch", { name: "New pictures every night" }));
    expect(getOwnThemes()[0]?.background?.nightly).toBe(true);
    expect(screen.getByText(/fresh set of 4 from the idea at 2:30 AM/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "10 each night" }));
    expect(getOwnThemes()[0]?.background?.count).toBe(10);
    await waitFor(() => {
      const puts = calls.filter((c) => c.method === "PUT");
      expect((puts.at(-1)?.body as { background: Background }).background).toMatchObject({
        nightly: true,
        count: 10,
      });
    });
  });

  it("says when the box can't make pictures, and keeps photos open", async () => {
    box([mine({})], { available: false });
    setOwnThemes([mine({})]);
    setThemePref("mine-a");
    render(<ThemeEditor onLabel={() => {}} />);
    openBackground();
    expect(await screen.findByText(/no image model/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Generate/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Photo/ })).toBeEnabled();
  });

  it("shows the idea a picture was made from, and makes more from it", async () => {
    const { calls } = box([mine({ images: [PIC(1), PIC(2)] })]);
    setOwnThemes([mine({ images: [PIC(1), PIC(2)] })]);
    setThemePref("mine-a");
    render(<ThemeEditor onLabel={() => {}} />);
    openBackground();
    fireEvent.click(screen.getByRole("button", { name: "Picture 2: see its idea" }));
    expect(await screen.findByText(/This one is a photo/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Use this idea" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Picture 1: see its idea" }));
    expect(await screen.findByText("Misty mountains at dusk")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use this idea" }));
    expect(screen.getByLabelText("Idea")).toHaveValue("Misty mountains at dusk");
    // Suggestions are asked for with the idea in hand, so one can be a variation of it.
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/ideas"))).toBe(true));
    expect(calls.find((c) => c.path.endsWith("/ideas"))?.body).toEqual({
      draft: "Misty mountains at dusk",
    });
  });

  it("fills the idea from a suggestion, and asks again for more", async () => {
    const { calls } = box([mine({ dim: 40 })]);
    setOwnThemes([mine({ dim: 40 })]);
    setThemePref("mine-a");
    render(<ThemeEditor onLabel={() => {}} />);
    openBackground();
    fireEvent.click(await screen.findByRole("button", { name: /Generate/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Dunes at blue hour" }));
    expect(screen.getByLabelText("Idea")).toHaveValue("Dunes at blue hour");
    fireEvent.click(screen.getByRole("button", { name: "More ideas" }));
    await waitFor(() => expect(calls.filter((c) => c.path.endsWith("/ideas"))).toHaveLength(2));
    expect(calls.filter((c) => c.path.endsWith("/ideas")).at(-1)?.body).toEqual({
      draft: "Dunes at blue hour",
    });
  });

  it("shows how each picture of a set will differ, and keeps the choice for the nightly set", async () => {
    const { calls } = box([mine({ dim: 40 })]);
    setOwnThemes([mine({ dim: 40 })]);
    setThemePref("mine-a");
    render(<ThemeEditor onLabel={() => {}} />);
    openBackground();
    fireEvent.click(await screen.findByRole("button", { name: /Generate/ }));
    const list = await screen.findByRole("list", { name: "How each picture differs" });
    expect(list.querySelectorAll("li")).toHaveLength(4);
    expect(screen.getByText("color 1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use the theme's colors" }));
    await waitFor(() => expect(calls.some((c) => c.path.includes("palette=theme"))).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "Time of day" }));
    expect(await screen.findByText("time 1")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Use the full wheel" })).toBeNull();
    // One picture is no series: nothing to vary.
    fireEvent.click(screen.getByRole("button", { name: "1" }));
    expect(screen.queryByRole("button", { name: "Time of day" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "10" }));
    fireEvent.change(screen.getByLabelText("Idea"), { target: { value: "dunes" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Generate" }).at(-1) as HTMLElement);
    await waitFor(() =>
      expect(calls.some((c) => c.path.endsWith("/background/generate"))).toBe(true),
    );
    expect(calls.find((c) => c.path.endsWith("/background/generate"))?.body).toMatchObject({
      count: 10,
      vary: "time",
      palette: "theme",
    });
    expect(getOwnThemes()[0]?.background).toMatchObject({ vary: "time", palette: "theme" });
  });
});
