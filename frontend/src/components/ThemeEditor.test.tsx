import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getOwnThemes, getSystemPair, getThemePref, setOwnThemes, setThemePref } from "../theme";
import { BUILTIN_THEMES, type Colors } from "../themeColors";
import { ThemeEditor } from "./ThemeEditor";

const DARK = BUILTIN_THEMES[0]?.colors as Colors;
const MINE = { id: "mine-a", name: "Warm", colors: { ...DARK, bg: "#100d0b" } };

type Stored = { id: string; name: string; colors: Colors };

function box(initial: Stored[] = [], opts: { down?: () => boolean } = {}) {
  const writes: { method: string; id: string; body?: Omit<Stored, "id"> }[] = [];
  const state = { themes: [...initial] };
  const ok = () =>
    new Response(JSON.stringify({ themes: state.themes }), {
      headers: { "Content-Type": "application/json" },
    });
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const method = init?.method ?? "GET";
      if (path === "/api/themes" && method === "GET") return ok();
      const id = path.match(/^\/api\/themes\/(.+)$/)?.[1];
      if (!id) return new Response("{}", { status: 500 });
      if (opts.down?.()) return new Response(JSON.stringify({ detail: "down" }), { status: 503 });
      if (method === "PUT") {
        const body = JSON.parse(String(init?.body));
        writes.push({ method, id, body });
        const theme = { id, ...body };
        state.themes = state.themes.some((t) => t.id === id)
          ? state.themes.map((t) => (t.id === id ? theme : t))
          : [...state.themes, theme];
      } else {
        writes.push({ method, id });
        state.themes = state.themes.filter((t) => t.id !== id);
      }
      return ok();
    }),
  );
  return { writes, state };
}

function mount() {
  const onLabel = vi.fn();
  render(<ThemeEditor onLabel={onLabel} />);
  return onLabel;
}

// A color's row, not the "Background picture" row above them.
const color = (name: string) =>
  screen.getByRole("button", { name: new RegExp(`^${name} (?!picture)`) });

beforeEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute("style");
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("ThemeEditor", () => {
  it("picks a theme for this phone", () => {
    box();
    setThemePref("dark");
    const onLabel = mount();
    fireEvent.click(screen.getByRole("button", { name: "Midnight" }));
    expect(getThemePref()).toBe("midnight");
    expect(onLabel).toHaveBeenLastCalledWith("Midnight");
    expect(screen.getByText("Colors · Midnight")).toBeInTheDocument();
  });

  it("keeps a built-in as it was: an edit is a draft until saved as new", async () => {
    const { writes: puts } = box();
    setThemePref("dark-bright");
    const onLabel = mount();
    fireEvent.click(color("Accent"));
    fireEvent.change(screen.getByLabelText("Accent hex"), { target: { value: "#D0A070" } });
    expect(document.documentElement.style.getPropertyValue("--steel")).toBe("#d0a070");
    expect(screen.getByText("Dark+ is built in. Keep these colors?")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(document.documentElement.style.getPropertyValue("--steel")).toBe("");
    expect(screen.queryByText(/is built in/)).toBeNull();

    fireEvent.change(screen.getByLabelText("Accent hex"), { target: { value: "#d0a070" } });
    fireEvent.click(screen.getByRole("button", { name: "Save as new" }));
    fireEvent.change(screen.getByLabelText("Name the new theme"), {
      target: { value: " Amber  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(puts).toHaveLength(1));
    const saved = puts[0];
    expect(saved?.body?.name).toBe("Amber");
    expect(saved?.body?.colors.steel).toBe("#d0a070");
    expect(saved?.body?.colors.border).toBe("#464a52");
    expect(getThemePref()).toBe(saved?.id);
    expect(onLabel).toHaveBeenLastCalledWith("Amber");
    expect(BUILTIN_THEMES[1]?.colors.steel).toBe("#7fa7c9");
  });

  it("changes an own theme in place and saves it after a pause", async () => {
    const { writes: puts } = box([MINE]);
    setOwnThemes([MINE]);
    setThemePref("mine-a");
    mount();
    fireEvent.click(color("Lines"));
    fireEvent.change(screen.getByLabelText("Lines hex"), { target: { value: "#555555" } });
    expect(screen.queryByText(/is built in/)).toBeNull();
    expect(document.documentElement.style.getPropertyValue("--border")).toBe("#555555");
    await waitFor(() => expect(puts.at(-1)?.body?.colors.border).toBe("#555555"));
    expect(puts).toHaveLength(1);
    expect(getOwnThemes()[0]?.colors.border).toBe("#555555");
  });

  it("renames and deletes an own theme", async () => {
    const { writes: puts } = box([MINE]);
    setOwnThemes([MINE]);
    setThemePref("mine-a");
    const onLabel = mount();
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    fireEvent.change(screen.getByLabelText("Rename"), { target: { value: "Kitchen" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts.at(-1)?.body?.name).toBe("Kitchen"));
    expect(onLabel).toHaveBeenLastCalledWith("Kitchen");

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Tap again to delete Kitchen" }));
    await waitFor(() => expect(puts.at(-1)).toEqual({ method: "DELETE", id: "mine-a" }));
    expect(getThemePref()).toBe("dark-bright");
  });

  it("follows the phone with a pick for dark and one for light", () => {
    box();
    mount();
    expect(
      within(screen.getByRole("group", { name: "Theme mode" })).getByRole("button", {
        name: "Follow phone",
      }),
    ).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Midnight" }));
    fireEvent.click(screen.getByRole("button", { name: /^When light/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Paper/ }));
    expect(getSystemPair()).toEqual({ dark: "midnight", light: "paper" });
    expect(getThemePref()).toBe("system");
    expect(screen.getByRole("button", { name: "Paper, when light" })).toBeInTheDocument();
  });

  it("warns when words would be hard to read", () => {
    box();
    setThemePref("dark");
    mount();
    fireEvent.click(color("Text"));
    fireEvent.change(screen.getByLabelText("Text hex"), { target: { value: "#111213" } });
    expect(screen.getByText(/Text on background may be hard to read/)).toBeInTheDocument();
  });

  it("keeps a change the box missed through the next sync, and sends it later", async () => {
    let down = true;
    const { state } = box([], { down: () => down });
    setThemePref("dark");
    mount();
    fireEvent.click(screen.getByRole("button", { name: /Copy Dark/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(screen.getByText(/Couldn't reach the box. It's kept on this phone/)).toBeVisible(),
    );
    const id = getThemePref();
    expect(getOwnThemes().map((t) => t.id)).toEqual([id]);

    // The editor opens again while the box is still behind: the sync must not drop it.
    cleanup();
    mount();
    await waitFor(() => expect(screen.getByText("Colors · Dark (mine)")).toBeInTheDocument());
    expect(getOwnThemes().map((t) => t.id)).toEqual([id]);

    down = false;
    cleanup();
    mount();
    await waitFor(() => expect(state.themes.map((t) => t.id)).toEqual([id]));
    expect(localStorage.getItem("jbrain.themes.pending")).toBeNull();
  });

  it("puts the saved theme back when switching slots with a draft open", () => {
    box();
    mount();
    fireEvent.click(color("Background"));
    fireEvent.change(screen.getByLabelText("Background hex"), { target: { value: "#330000" } });
    expect(document.documentElement.style.getPropertyValue("--bg")).toBe("#330000");
    fireEvent.click(screen.getByRole("button", { name: /^When light/ }));
    expect(document.documentElement.style.getPropertyValue("--bg")).toBe("");
  });

  it("drops a theme another phone deleted and wears Dark instead", async () => {
    box([]);
    setOwnThemes([MINE]);
    setThemePref("mine-a");
    const onLabel = mount();
    await waitFor(() => expect(onLabel).toHaveBeenLastCalledWith("Dark"));
    expect(screen.getByText("Colors · Dark")).toBeInTheDocument();
  });

  it("says so when the box refuses a theme, and offers no copy past fifty", async () => {
    const many = Array.from({ length: 50 }, (_, i) => ({ ...MINE, id: `mine-${i}` }));
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (_input, init) =>
        (init?.method ?? "GET") === "GET"
          ? new Response(JSON.stringify({ themes: many.slice(0, 49) }), {
              headers: { "Content-Type": "application/json" },
            })
          : new Response(JSON.stringify({ detail: "at most 50 themes" }), { status: 409 }),
      ),
    );
    setThemePref("dark");
    mount();
    await waitFor(() => expect(getOwnThemes()).toHaveLength(49));
    fireEvent.click(screen.getByRole("button", { name: /Copy Dark/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(screen.getByText("The box didn't keep that change: at most 50 themes")).toBeVisible(),
    );
    cleanup();
    setOwnThemes(many);
    mount();
    expect(screen.queryByRole("button", { name: /Copy Dark/ })).toBeNull();
  });
});
