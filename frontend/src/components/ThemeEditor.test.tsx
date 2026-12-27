import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getOwnThemes, getSystemPair, getThemePref, setOwnThemes, setThemePref } from "../theme";
import { BUILTIN_THEMES, type Colors } from "../themeColors";
import { ThemeEditor } from "./ThemeEditor";

const DARK = BUILTIN_THEMES[0]?.colors as Colors;
const MINE = { id: "mine-a", name: "Warm", colors: { ...DARK, bg: "#100d0b" } };

function box(initial: unknown[] = []) {
  const puts: { themes: { id: string; name: string; colors: Colors }[] }[] = [];
  let themes = initial;
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      if (String(input) !== "/api/themes") return new Response("{}", { status: 500 });
      if ((init?.method ?? "GET") === "PUT") {
        const body = JSON.parse(String(init?.body));
        puts.push(body);
        themes = body.themes;
      }
      return new Response(JSON.stringify({ themes }), {
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return puts;
}

function mount() {
  const onLabel = vi.fn();
  render(<ThemeEditor onLabel={onLabel} />);
  return onLabel;
}

const color = (name: string) => screen.getByRole("button", { name: new RegExp(`^${name} `) });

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
    const puts = box();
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
    const saved = puts[0]?.themes[0];
    expect(saved?.name).toBe("Amber");
    expect(saved?.colors.steel).toBe("#d0a070");
    expect(saved?.colors.border).toBe("#464a52");
    expect(getThemePref()).toBe(saved?.id);
    expect(onLabel).toHaveBeenLastCalledWith("Amber");
    expect(BUILTIN_THEMES[1]?.colors.steel).toBe("#7fa7c9");
  });

  it("changes an own theme in place and saves it after a pause", async () => {
    const puts = box([MINE]);
    setOwnThemes([MINE]);
    setThemePref("mine-a");
    mount();
    fireEvent.click(color("Lines"));
    fireEvent.change(screen.getByLabelText("Lines hex"), { target: { value: "#555555" } });
    expect(screen.queryByText(/is built in/)).toBeNull();
    expect(document.documentElement.style.getPropertyValue("--border")).toBe("#555555");
    await waitFor(() => expect(puts.at(-1)?.themes[0]?.colors.border).toBe("#555555"));
    expect(getOwnThemes()[0]?.colors.border).toBe("#555555");
  });

  it("renames and deletes an own theme", async () => {
    const puts = box([MINE]);
    setOwnThemes([MINE]);
    setThemePref("mine-a");
    const onLabel = mount();
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    fireEvent.change(screen.getByLabelText("Rename"), { target: { value: "Kitchen" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts.at(-1)?.themes[0]?.name).toBe("Kitchen"));
    expect(onLabel).toHaveBeenLastCalledWith("Kitchen");

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Tap again to delete Kitchen" }));
    await waitFor(() => expect(puts.at(-1)?.themes).toEqual([]));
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

  it("keeps the colors on this phone when the box can't save", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (_input, init) =>
        (init?.method ?? "GET") === "PUT"
          ? new Response(JSON.stringify({ detail: "down" }), { status: 503 })
          : new Response(JSON.stringify({ themes: [] }), {
              headers: { "Content-Type": "application/json" },
            }),
      ),
    );
    setThemePref("dark");
    mount();
    fireEvent.click(screen.getByRole("button", { name: /^\+?\s*Copy Dark/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(screen.getByText("Couldn't save to the box. It's kept on this phone.")).toBeVisible(),
    );
    expect(getOwnThemes()).toHaveLength(1);
  });
});
