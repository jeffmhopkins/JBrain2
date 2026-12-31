import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { asTravellerLists, resetMockRpg, rpgRoute } from "../api/mockRpg";
import { RpgScreen } from "../screens/RpgScreen";
import { CastSheet } from "./CastSheet";
import { CharacterVoiceCard } from "./CharacterVoice";
import { VoicesSheet, voiceGender } from "./VoicesSheet";

// Voiced play against the dev:mock RPG routes: the game's Voice switch, the parts it renders
// on the box, and the Voices sheet that sets who sounds like what.
const calls: { path: string; method: string; body: unknown; query: string }[] = [];
let played: string[] = [];

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  resetMockRpg();
  calls.length = 0;
  played = [];
  vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
    const url = new URL(input, "http://box");
    const method = init?.method ?? "GET";
    calls.push({
      path: url.pathname,
      method,
      body: init?.body ? JSON.parse(String(init.body)) : null,
      query: url.search,
    });
    if (url.pathname === "/api/brain/voices") {
      return json({ voices: ["kokoro-af_heart", "kokoro-am_puck", "kokoro-bf_emma"] });
    }
    if (url.pathname === "/api/brain/tts") {
      return new Response(new Blob([url.searchParams.get("text") ?? ""]), {
        headers: { "Content-Type": "audio/wav" },
      });
    }
    return asTravellerLists(url.pathname, method, rpgRoute(url.pathname, method, url, init, json));
  });
  URL.createObjectURL = vi.fn(() => "blob:clip");
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(function (
    this: HTMLMediaElement,
  ) {
    played.push(this.src);
    setTimeout(() => this.onended?.(new Event("ended")), 0);
    return Promise.resolve();
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function openGame(title: string) {
  render(<RpgScreen />);
  const games = await screen.findByLabelText("Games");
  fireEvent.click(await within(games).findByText(title, { selector: ".rpg-t" }));
  await screen.findByText(title, { selector: ".rpg-head-t" });
}

const tts = () => calls.filter((c) => c.path === "/api/brain/tts");

describe("voiced play", () => {
  it("turns Voice on and reads the GM's newest line in Vesper's voice", async () => {
    await openGame("The Lantern job");
    const toggle = await screen.findByRole("button", { name: "Voice" });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    // Off, nothing is read.
    expect(tts()).toEqual([]);
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle.getAttribute("aria-pressed")).toBe("true"));
    expect(calls.find((c) => c.path.endsWith("/voice/on"))?.body).toEqual({ on: true });
    await waitFor(() => expect(tts().length).toBeGreaterThan(0));
    const first = new URLSearchParams(tts()[0]?.query);
    expect(first.get("voice")).toBe("kokoro-bf_emma");
    // The read started at the GM's newest line, not the top of the transcript.
    const read = calls.find((c) => c.path.endsWith("/voice") && !c.query.includes("1000000"));
    expect(Number(new URLSearchParams(read?.query).get("start"))).toBeGreaterThan(0);
    await waitFor(() => expect(played.filter((s) => s === "blob:clip").length).toBe(tts().length));

    fireEvent.click(toggle);
    await waitFor(() => expect(toggle.getAttribute("aria-pressed")).toBe("false"));
    expect(calls.filter((c) => c.path.endsWith("/voice/on")).map((c) => c.body)).toEqual([
      { on: true },
      { on: false },
    ]);
  });

  it("waits for a tap when the game opens with Voice already on", async () => {
    await act(async () => {
      await fetch("/api/rpg/games/1/voice/on", {
        method: "PUT",
        body: JSON.stringify({ on: true }),
      });
    });
    await openGame("The Lantern job");
    const toggle = await screen.findByRole("button", { name: "Voice" });
    await waitFor(() => expect(toggle.textContent).toContain("Tap"));
    expect(tts()).toEqual([]);
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle.textContent).not.toContain("Tap"));
    // The tap unlocks sound without turning Voice off.
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(calls.filter((c) => c.path.endsWith("/voice/on")).length).toBe(1);
  });

  it("sets Vesper and the NPC pools, saving once per burst, and holds no crew", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<VoicesSheet onClose={() => {}} />);
    const pitch = (await screen.findAllByLabelText("Pitch"))[0] as HTMLInputElement;
    fireEvent.change(pitch, { target: { value: "-1" } });
    fireEvent.change(pitch, { target: { value: "-2" } });
    fireEvent.change(screen.getByLabelText("Speed"), { target: { value: "0.9" } });
    // A character's voice is set on their own sheet, not here.
    expect(screen.queryByLabelText("Speaking pitch")).toBeNull();
    await act(async () => {
      vi.advanceTimersByTime(700);
    });
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const puts = calls.filter((c) => c.path === "/api/rpg/voices" && c.method === "PUT");
    expect(puts).toHaveLength(1);
    // Only what moved: the voice this sheet read may be one the box has since made.
    expect(puts[0]?.body).toEqual({ gm: { pitch: -2, speed: 0.9 } });
    // A pool keeps its last voice; adding one plays it.
    const women = screen.getByText("Women").parentElement as HTMLElement;
    fireEvent.click(within(women).getByRole("button", { name: "Heart" }));
    await act(async () => {
      vi.advanceTimersByTime(700);
    });
    await waitFor(() =>
      expect(calls.filter((c) => c.method === "PUT").at(-1)?.body).toEqual({
        npc: {
          female: ["kokoro-af_bella", "kokoro-bf_isabella", "kokoro-af_heart"],
          male: ["kokoro-am_michael", "kokoro-bm_george"],
        },
      }),
    );
    expect(tts().some((c) => c.query.includes("kokoro-af_heart"))).toBe(true);
    vi.useRealTimers();
  });

  it("holds a part the phone refused and plays it after a tap", async () => {
    let refuse = true;
    vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(function (
      this: HTMLMediaElement,
    ) {
      if (this.src === "blob:clip" && refuse) {
        refuse = false;
        return Promise.reject(new DOMException("no", "NotAllowedError"));
      }
      played.push(this.src);
      setTimeout(() => this.onended?.(new Event("ended")), 0);
      return Promise.resolve();
    });
    await openGame("The Lantern job");
    const toggle = await screen.findByRole("button", { name: "Voice" });
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle.textContent).toContain("Tap"));
    expect(played.filter((s) => s === "blob:clip")).toEqual([]);
    fireEvent.click(toggle);
    // The refused part plays first, then the rest; nothing is lost and Voice stays on.
    await waitFor(() => expect(played.filter((s) => s === "blob:clip").length).toBe(tts().length));
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
  });

  it("keeps an edit whose save failed and sends it with the next one", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let fail = true;
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
      if (init?.method === "PUT" && fail) {
        fail = false;
        calls.push({ path: "/api/rpg/voices", method: "PUT-FAILED", body: null, query: "" });
        return json({ detail: "busy" }, 503);
      }
      return real(input, init);
    });
    render(<VoicesSheet onClose={() => {}} />);
    const pitch = (await screen.findAllByLabelText("Pitch"))[0] as HTMLInputElement;
    fireEvent.change(pitch, { target: { value: "-2" } });
    await act(async () => {
      vi.advanceTimersByTime(700);
    });
    expect(await screen.findByText(/Not saved/)).toBeTruthy();
    const women = screen.getByText("Women").parentElement as HTMLElement;
    fireEvent.click(within(women).getByRole("button", { name: "Heart" }));
    await act(async () => {
      vi.advanceTimersByTime(700);
    });
    await waitFor(() =>
      expect(calls.filter((c) => c.method === "PUT").at(-1)?.body).toEqual({
        gm: { pitch: -2 },
        npc: {
          female: ["kokoro-af_bella", "kokoro-bf_isabella", "kokoro-af_heart"],
          male: ["kokoro-am_michael", "kokoro-bm_george"],
        },
      }),
    );
    vi.useRealTimers();
  });

  it("sets a character's voice on their own card and tests it at both pitches", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<CharacterVoiceCard id={1} />);
    const speaking = (await screen.findByLabelText("Speaking pitch")) as HTMLInputElement;
    expect(screen.getByText(/picked for them/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Narration pitch"), { target: { value: "-1" } });
    fireEvent.change(speaking, { target: { value: "2" } });
    await act(async () => {
      vi.advanceTimersByTime(700);
    });
    await waitFor(() =>
      expect(calls.filter((c) => c.method === "PUT").map((c) => c.body)).toEqual([
        {
          characters: {
            // The voice itself didn't move, so it isn't sent.
            "1": { narration_pitch: -1, speaking_pitch: 2 },
          },
        },
      ]),
    );
    expect(screen.queryByText(/picked for them/)).toBeNull();
    vi.useRealTimers();
    fireEvent.click(screen.getByRole("button", { name: "Test Rook's voice" }));
    await waitFor(() => expect(tts()).toHaveLength(2));
    const [act1, line] = tts().map((c) => new URLSearchParams(c.query));
    expect([act1?.get("voice"), act1?.get("pitch")]).toEqual(["kokoro-am_fenrir", "-1"]);
    expect(line?.get("pitch")).toBe("2");
  });

  it("offers Qwen3 and cloned voices to Vesper and the crew, never to the NPC pools", async () => {
    const clone = "qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666";
    vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
      const url = new URL(input, "http://box");
      if (url.pathname === "/api/brain/voices") {
        return json({
          voices: ["kokoro-af_heart", "qwen3-ryan", clone],
          names: { [clone]: "Old man" },
          clones: true,
        });
      }
      const method = init?.method ?? "GET";
      return asTravellerLists(
        url.pathname,
        method,
        rpgRoute(url.pathname, method, url, init, json),
      );
    });
    render(<VoicesSheet onClose={() => {}} />);
    const vesper = (await screen.findByLabelText("Vesper's voice")) as HTMLSelectElement;
    await waitFor(() => expect(within(vesper).queryByText("Old man · GPU")).toBeTruthy());
    expect(within(vesper).getByText("Ryan · English · GPU")).toBeTruthy();
    const women = screen.getByText("Women").parentElement as HTMLElement;
    expect(within(women).queryByRole("button", { name: /Ryan|Old man/ })).toBeNull();
    cleanup();
    render(<CharacterVoiceCard id={1} />);
    await waitFor(() => expect(screen.queryByText("Old man · GPU")).toBeTruthy());
  });

  it("makes an NPC a voice from their notes on the Cast sheet and keeps it for them", async () => {
    const made = "qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666";
    vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
      const url = new URL(input, "http://box");
      const method = init?.method ?? "GET";
      calls.push({
        path: url.pathname,
        method,
        body: init?.body ? JSON.parse(String(init.body)) : null,
        query: url.search,
      });
      if (url.pathname === "/api/brain/voices") {
        return json({ voices: ["kokoro-af_bella"], names: {}, clones: true, design: true });
      }
      if (url.pathname === "/api/brain/voice-clones/design") {
        return json({ audio: btoa("RIFF"), seconds: 12, transcript: "Hello there." });
      }
      if (url.pathname === "/api/brain/voice-clones" && method === "POST") {
        return json({
          id: "0b9c2d4e-1111-4222-8333-444455556666",
          name: "Mara Voss",
          transcript: "Hello there.",
          seconds: 12,
          created_at: "2026-12-31T00:00:00Z",
          voice: made,
          voice_npu: made.replace("qwen3-", "qwen3-npu-"),
        });
      }
      return asTravellerLists(
        url.pathname,
        method,
        rpgRoute(url.pathname, method, url, init, json),
      );
    });
    URL.createObjectURL = vi.fn(() => "blob:sample");
    const game = 1;
    render(<CastSheet game={game} onClose={() => {}} />);
    await screen.findByLabelText("Mara Voss's voice");
    fireEvent.click(await screen.findByRole("button", { name: "Describe a voice" }));
    const box = (await screen.findByLabelText("What should it sound like?")) as HTMLTextAreaElement;
    expect(box.value).toContain("Mara Voss");
    fireEvent.click(screen.getByRole("button", { name: "Make a sample" }));
    const save = await screen.findByRole("button", { name: "Save voice" });
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("Mara Voss");
    fireEvent.click(save);
    await waitFor(() =>
      expect(calls.find((c) => c.path.endsWith("/cast/mara-voss"))?.body).toEqual({ voice: made }),
    );
    expect(await screen.findByText(/their own voice/)).toBeTruthy();
  });

  it("sorts box voices into pools by their accent prefix", () => {
    expect(voiceGender("kokoro-af_heart")).toBe("female");
    expect(voiceGender("kokoro-bm_george")).toBe("male");
    expect(voiceGender("kokoro-narrator")).toBeNull();
  });
});

describe("a voice's own sound at the table", () => {
  it("reads a part with the effects its voice carries", async () => {
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
      const res = await base(input, init);
      const url = new URL(input, "http://box");
      if (!/^\/api\/rpg\/games\/\d+\/voice$/.test(url.pathname) || init?.method) return res;
      const script = await res.json();
      for (const line of script.lines ?? [])
        for (const part of line.parts) Object.assign(part, { robot: true });
      return json(script);
    });
    await openGame("The Lantern job");
    fireEvent.click(await screen.findByRole("button", { name: "Voice" }));
    await waitFor(() => expect(tts().length).toBeGreaterThan(0));
    expect(new URLSearchParams(tts()[0]?.query).get("robot")).toBe("1");
  });
});
