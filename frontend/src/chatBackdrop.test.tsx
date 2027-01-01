import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { phoneSize, useChatBackdrop } from "./chatBackdrop";
import { setOwnThemes, setThemePref } from "./theme";
import { BUILTIN_THEMES, type Colors, type Theme } from "./themeColors";

const DARK = BUILTIN_THEMES[0]?.colors as Colors;
const PIC = (n: number) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`;

function withPictures(images: string[], dim = 40): Theme {
  return {
    id: "mine-a",
    name: "Night",
    colors: { ...DARK },
    background: { dim, idea: "", count: 4, nightly: false, images },
  };
}

function box(answer: (session: string) => string | null) {
  const asked: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (_input, init) => {
      const session = (JSON.parse(String(init?.body)) as { session_id: string }).session_id;
      asked.push(session);
      return new Response(JSON.stringify({ image_id: answer(session) }), {
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return asked;
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("useChatBackdrop", () => {
  it("is nothing under a theme without pictures", () => {
    const asked = box(() => null);
    setThemePref("dark");
    expect(renderHook(() => useChatBackdrop("s1")).result.current).toBeNull();
    setOwnThemes([withPictures([])]);
    setThemePref("mine-a");
    expect(renderHook(() => useChatBackdrop("s1")).result.current).toBeNull();
    expect(asked).toEqual([]);
  });

  it("asks the box once for each chat's picture, then keeps it", async () => {
    const asked = box((s) => (s === "s1" ? PIC(2) : PIC(1)));
    setOwnThemes([withPictures([PIC(1), PIC(2)], 65)]);
    setThemePref("mine-a");
    const { result, rerender } = renderHook(({ id }) => useChatBackdrop(id), {
      initialProps: { id: "s1" as string | null },
    });
    // The set's first stands in until the box answers.
    expect(result.current).toMatchObject({ url: `/api/images/generated/${PIC(1)}`, dim: 65 });
    await waitFor(() => expect(result.current?.url).toContain(PIC(2)));
    rerender({ id: "s2" });
    await waitFor(() => expect(asked).toEqual(["s1", "s2"]));
    rerender({ id: "s1" });
    expect(result.current?.url).toContain(PIC(2));
    expect(asked).toEqual(["s1", "s2"]); // cached
    // A chat not saved yet shows the set's first and asks nothing.
    rerender({ id: null });
    expect(result.current?.url).toContain(PIC(1));
    expect(asked).toHaveLength(2);
  });

  it("asks again when a chat's picture left the set, and follows a theme switch", async () => {
    const asked = box(() => PIC(3));
    localStorage.setItem("jbrain.theme.picks", JSON.stringify({ "mine-a/s1": PIC(1) }));
    setOwnThemes([withPictures([PIC(3)])]);
    setThemePref("mine-a");
    const { result } = renderHook(() => useChatBackdrop("s1"));
    await waitFor(() => expect(result.current?.url).toContain(PIC(3)));
    expect(asked).toEqual(["s1"]);
    act(() => setThemePref("dark"));
    expect(result.current).toBeNull();
  });

  it("shows a new chat the set's next picture, the one the box will give it", () => {
    box(() => PIC(3));
    const theme = withPictures([PIC(1), PIC(2), PIC(3)]);
    const bg = theme.background as NonNullable<Theme["background"]>;
    setOwnThemes([{ ...theme, background: { ...bg, next: 2 } }]);
    setThemePref("mine-a");
    const { result } = renderHook(() => useChatBackdrop(null));
    expect(result.current?.url).toContain(PIC(3));
  });

  it("gives a chat another picture on a shuffle, and keeps it", async () => {
    const asked: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        asked.push(`${String(input)} ${String(init?.body)}`);
        const image = String(input).endsWith("/shuffle") ? PIC(2) : PIC(1);
        return new Response(JSON.stringify({ image_id: image }), {
          headers: { "Content-Type": "application/json" },
        });
      }),
    );
    setOwnThemes([withPictures([PIC(1), PIC(2)])]);
    setThemePref("mine-a");
    const { result } = renderHook(() => useChatBackdrop("s1"));
    await waitFor(() => expect(asked[0]).toContain("/background/pick"));
    act(() => result.current?.shuffle?.());
    await waitFor(() => expect(result.current?.url).toContain(PIC(2)));
    expect(asked).toContain(
      `/api/themes/mine-a/background/shuffle {"session_id":"s1","showing":"${PIC(1)}"}`,
    );
    expect(JSON.parse(localStorage.getItem("jbrain.theme.picks") ?? "{}")).toEqual({
      "mine-a/s1": PIC(2),
    });
  });

  it("keeps a shuffle's picture when the first pick answers after it", async () => {
    let answerPick: (r: Response) => void = () => {};
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) => {
        const json = (body: unknown) =>
          new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
        if (String(input).endsWith("/shuffle")) return json({ image_id: PIC(2) });
        if (String(input).endsWith("/pick"))
          return new Promise<Response>((resolve) => {
            answerPick = resolve;
          });
        return json({ themes: [withPictures([PIC(1), PIC(2)])] });
      }),
    );
    setOwnThemes([withPictures([PIC(1), PIC(2)])]);
    setThemePref("mine-a");
    const { result } = renderHook(() => useChatBackdrop("s1"));
    act(() => result.current?.shuffle?.());
    await waitFor(() => expect(result.current?.url).toContain(PIC(2)));
    await act(async () => {
      answerPick(
        new Response(JSON.stringify({ image_id: PIC(1) }), {
          headers: { "Content-Type": "application/json" },
        }),
      );
      await new Promise((r) => setTimeout(r, 10));
    });
    expect(result.current?.url).toContain(PIC(2));
  });

  it("moves a new chat's stand-in to the box's new next on a shuffle", async () => {
    const theme = withPictures([PIC(1), PIC(2)]);
    const bg = theme.background as NonNullable<Theme["background"]>;
    const asked: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        asked.push(`${String(input)} ${String(init?.body)}`);
        const body = String(input).endsWith("/shuffle")
          ? { image_id: PIC(2) }
          : { themes: [{ ...theme, background: { ...bg, next: 1 } }] };
        return new Response(JSON.stringify(body), {
          headers: { "Content-Type": "application/json" },
        });
      }),
    );
    setOwnThemes([theme]);
    setThemePref("mine-a");
    const { result } = renderHook(() => useChatBackdrop(null));
    expect(result.current?.url).toContain(PIC(1));
    act(() => result.current?.shuffle?.());
    await waitFor(() => expect(result.current?.url).toContain(PIC(2)));
    expect(asked[0]).toBe(`/api/themes/mine-a/background/shuffle {"showing":"${PIC(1)}"}`);
  });

  it("shows a new chat its view's stand-in, and asks for another once a chat takes it", async () => {
    const asked: string[] = [];
    let standIn = PIC(3);
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        asked.push(`${String(input)} ${String(init?.body)}`);
        const url = String(input);
        const image = url.endsWith("/stand-in") ? standIn : url.endsWith("/pick") ? PIC(3) : null;
        return new Response(JSON.stringify({ image_id: image }), {
          headers: { "Content-Type": "application/json" },
        });
      }),
    );
    setOwnThemes([withPictures([PIC(1), PIC(2), PIC(3)])]);
    setThemePref("mine-a");
    const { result, rerender } = renderHook(({ id }) => useChatBackdrop(id, "research"), {
      initialProps: { id: null as string | null },
    });
    await waitFor(() => expect(result.current?.url).toContain(PIC(3)));
    expect(asked[0]).toBe('/api/themes/mine-a/background/stand-in {"view":"research"}');
    // The first message saves it: the chat keeps the stand-in, and the box draws a new one.
    standIn = PIC(1);
    rerender({ id: "s1" });
    expect(result.current?.url).toContain(PIC(3));
    await waitFor(() => expect(asked).toHaveLength(2));
    expect(asked[1]).toBe(
      '/api/themes/mine-a/background/pick {"session_id":"s1","view":"research"}',
    );
    rerender({ id: null });
    await waitFor(() => expect(result.current?.url).toContain(PIC(1)));
  });

  it("reads the phone's screen in device pixels, portrait", () => {
    vi.stubGlobal("screen", { width: 915, height: 412 });
    vi.stubGlobal("devicePixelRatio", 2.625);
    expect(phoneSize()).toEqual({ w: 1082, h: 2402 });
    vi.stubGlobal("screen", { width: 100, height: 100 });
    vi.stubGlobal("devicePixelRatio", 1);
    expect(phoneSize()).toEqual({ w: 320, h: 480 });
  });
});
