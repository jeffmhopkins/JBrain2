import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useCallback, useEffect, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type GrowbotVoice, api } from "../api/client";
import type { LineTick, StartLine } from "../voiceLine";
import { NEED_S } from "./GrowbotVoiceRecord";
import { GrowbotVoices, type VoiceSheet, lastHeard, pipCount, wellWord } from "./GrowbotVoices";

// The Voices tab (docs/mocks/voice-id/a-record-sheet.html): a row per voice, a person's sheet
// with an armed delete, and the record sheet that reads three lines in and sends each as one
// sample on Save, showing the box's words on a line it refuses.

const HOUR = 3_600_000;

// jsdom's Blob has no text().
function blobText(b: unknown): Promise<string> {
  return new Promise((resolve) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.readAsText(b as Blob);
  });
}

function voice(over: Partial<GrowbotVoice> = {}): GrowbotVoice {
  return {
    id: "v-jeff",
    name: "Jeff",
    samples: 14,
    seconds: 52,
    created_at: new Date(Date.now() - 20 * 24 * HOUR).toISOString(),
    last_heard_at: new Date(Date.now() - 2 * HOUR).toISOString(),
    ...over,
  };
}

interface Call {
  path: string;
  method: string;
  body: unknown;
  type: string | undefined;
}

/** The box: a list of voices and its routes. `refuse` answers a sample POST by its number, and
 *  a photo POST by its number made negative. */
function serve(start: GrowbotVoice[], refuse: Record<number, [number, string]> = {}) {
  const voices = [...start];
  const calls: Call[] = [];
  let samples = 0;
  let photos = 0;
  const json = (b: unknown, status = 200) =>
    new Response(JSON.stringify(b), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const raw = init?.body;
    const body = typeof raw === "string" ? JSON.parse(raw) : raw;
    const type = (init?.headers as Record<string, string> | undefined)?.["Content-Type"];
    calls.push({ path, method, body, type });
    if (path === "/api/growbot/voices" && method === "GET") return json(voices);
    if (path === "/api/growbot/voices" && method === "POST") {
      const name = (body as { name: string }).name;
      if (voices.some((v) => v.name === name)) {
        return json({ detail: `There's already a voice called ${name}.` }, 409);
      }
      const v = voice({
        id: "v-new",
        name,
        samples: 0,
        seconds: 0,
        last_heard_at: null,
      });
      voices.push(v);
      return json(v);
    }
    const ph = /^\/api\/growbot\/voices\/([^/]+)\/photos(?:\/(\d+))?$/.exec(path);
    if (ph) {
      const who = voices.find((x) => x.id === ph[1]);
      if (!who) return json({ detail: "no such voice" }, 404);
      const ids = who.photo_ids ?? [];
      if (method === "POST") {
        photos += 1;
        const no = refuse[-photos];
        if (no) return json({ detail: no[1] }, no[0]);
        who.photo_ids = [10 + photos, ...ids];
      } else {
        who.photo_ids = ids.filter((n) => n !== Number(ph[2]));
      }
      who.photo_at = who.photo_ids.length ? "2026-12-24T12:00:00Z" : null;
      return json(who);
    }
    const m = /^\/api\/growbot\/voices\/([^/]+)(\/samples)?$/.exec(path);
    const v = voices.find((x) => x.id === m?.[1]);
    if (!v) return json({ detail: "no such voice" }, 404);
    if (m?.[2] && method === "POST") {
      samples += 1;
      const no = refuse[samples];
      if (no) return json({ detail: no[1] }, no[0]);
      v.samples += 1;
      return json(v);
    }
    if (m?.[2] && method === "DELETE") {
      v.samples = 0;
      return json(v);
    }
    if (method === "PATCH") {
      const name = (body as { name: string }).name;
      if (name.includes("!")) return json({ detail: "Names are letters and digits." }, 409);
      v.name = name;
      return json(v);
    }
    if (method === "DELETE") {
      voices.splice(voices.indexOf(v), 1);
      return json({ ok: true });
    }
    return json({}, 404);
  });
  return { calls, voices };
}

/** A mic the test speaks into: `speak` feeds it seconds of speech, and the take's WAV is made
 *  of that many seconds so the sample can be told apart. */
function fakeMic() {
  const mic = {
    tick: null as LineTick | null,
    live: 0,
    cancels: 0,
    takes: 0,
    heard: 0,
    deny: false,
  };
  const start: StartLine = async (onTick) => {
    if (mic.deny) throw new Error("NotAllowedError");
    mic.tick = onTick;
    mic.live += 1;
    mic.heard = 0;
    return {
      stop: () => {
        mic.live -= 1;
        mic.takes += 1;
        return {
          wav: new Blob([`take ${mic.takes}`], { type: "audio/wav" }),
          speech: mic.heard,
        };
      },
      cancel: () => {
        mic.live -= 1;
        mic.cancels += 1;
      },
    };
  };
  const speak = (secs: number) =>
    act(() => {
      mic.heard = secs;
      mic.tick?.(0.6, secs);
    });
  return { mic, start, speak };
}

const shrink = async (f: Blob) => new Blob([`small ${await blobText(f)}`], { type: "image/jpeg" });

function Harness({ record, initial }: { record?: StartLine; initial?: VoiceSheet }) {
  const [voices, setVoices] = useState<GrowbotVoice[] | null>(null);
  const [sheet, setSheet] = useState<VoiceSheet>(initial ?? null);
  const [said, setSaid] = useState("");
  const reload = useCallback(async () => setVoices(await api.growbotVoices()), []);
  useEffect(() => {
    void reload();
  }, [reload]);
  return (
    <>
      <GrowbotVoices
        voices={voices}
        error=""
        sheet={sheet}
        onSheet={setSheet}
        reload={reload}
        say={setSaid}
        record={record}
        shrink={shrink}
      />
      <button type="button" onClick={() => setSheet({ kind: "record", mode: "add" })}>
        Add a person
      </button>
      <output data-testid="said">{said}</output>
    </>
  );
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function readLine(speak: (s: number) => Promise<void> | void, n: number) {
  const dialog = screen.getByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: `Record line ${n}` }));
  await within(dialog).findByRole("button", { name: "Stop" });
  await speak(1);
  await speak(NEED_S);
  await within(dialog).findByText(`Line ${n}, caught:`, { exact: false });
}

describe("the voice words", () => {
  it("fills a pip per two samples and knows a voice well at ten", () => {
    expect([0, 1, 2, 3, 9, 10, 30].map(pipCount)).toEqual([0, 1, 1, 2, 5, 5, 5]);
    expect([0, 4, 9, 10, 14].map(wellWord)).toEqual([
      "no samples yet",
      "getting there",
      "getting there",
      "knows well",
      "knows well",
    ]);
    const now = Date.now();
    expect(lastHeard(voice({ last_heard_at: new Date(now - 2 * HOUR).toISOString() }), now)).toBe(
      "Last heard 2 h ago",
    );
    expect(lastHeard(voice({ last_heard_at: null }))).toBe("Not heard yet");
  });
});

describe("GrowbotVoices", () => {
  it("lists each person with their samples, how well they're known and when last heard", async () => {
    serve([
      voice(),
      voice({
        id: "v-quorra",
        name: "Quorra",
        samples: 4,
        last_heard_at: null,
      }),
    ]);
    render(<Harness />);
    const jeff = await screen.findByRole("button", {
      name: "Jeff — 14 samples, knows well",
    });
    expect(jeff).toHaveTextContent("14 samples · knows well");
    expect(jeff).toHaveTextContent("Last heard 2 h ago");
    const quorra = screen.getByRole("button", {
      name: "Quorra — 4 samples, getting there",
    });
    expect(quorra).toHaveTextContent("Not heard yet");
    expect(quorra.querySelectorAll(".gb-vo-pips i.on")).toHaveLength(2);
    expect(screen.getByText(/No recording is kept — only the voiceprint/)).toBeInTheDocument();
  });

  it("says every voice is a guess until a person is added", async () => {
    serve([]);
    render(<Harness />);
    expect(await screen.findByText("No voices yet")).toBeInTheDocument();
    expect(screen.getByText("Add a person below. Until then every voice is a guess.")).toBeTruthy();
  });

  it("deletes a person's voice only on a second tap", async () => {
    const box = serve([voice(), voice({ id: "v-quorra", name: "Quorra", samples: 4 })]);
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: /^Quorra —/ }));
    const sheet = screen.getByRole("dialog", { name: "Quorra" });
    expect(sheet).toHaveTextContent("4 samples is a start, so Quorra may be mixed up");
    fireEvent.click(within(sheet).getByRole("button", { name: "Delete Quorra's voice" }));
    expect(box.calls.some((c) => c.method === "DELETE")).toBe(false);
    fireEvent.click(
      within(sheet).getByRole("button", {
        name: "Tap again — forget Quorra's voice",
      }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("said")).toHaveTextContent("Every persona forgot Quorra's voice."),
    );
    expect(box.calls.find((c) => c.method === "DELETE")?.path).toBe("/api/growbot/voices/v-quorra");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Quorra —/ })).toBeNull();
  });

  it("adds several photos at once, each shrunk, and removes one with two taps", async () => {
    const box = serve([voice({ photo_at: null, photo_ids: [] })]);
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: /^Jeff —/ }));
    const sheet = screen.getByRole("dialog", { name: "Jeff" });
    expect(sheet).toHaveTextContent("No photo yet");
    const files = ["front", "left", "right"].map(
      (n) => new File([n], `${n}.jpg`, { type: "image/jpeg" }),
    );
    fireEvent.change(within(sheet).getByLabelText("Photos of Jeff"), {
      target: { files },
    });
    await waitFor(() =>
      expect(screen.getByTestId("said")).toHaveTextContent(
        "Every persona will know Jeff's face more surely.",
      ),
    );
    const posts = box.calls.filter((c) => c.method === "POST");
    expect(posts.map((c) => c.path)).toEqual(Array(3).fill("/api/growbot/voices/v-jeff/photos"));
    expect(posts.every((c) => c.type === "image/jpeg")).toBe(true);
    expect(await Promise.all(posts.map((c) => blobText(c.body)))).toEqual([
      "small front",
      "small left",
      "small right",
    ]);
    await waitFor(() => expect(sheet).toHaveTextContent("Their face · 3 of 5 photos"));
    const shots = sheet.querySelectorAll(".gb-vo-shot img");
    expect([...shots].map((s) => s.getAttribute("src"))).toEqual([
      "/api/growbot/voices/v-jeff/photos/13",
      "/api/growbot/voices/v-jeff/photos/12",
      "/api/growbot/voices/v-jeff/photos/11",
    ]);
    expect(sheet).toHaveTextContent("Every persona knows this face when it sees it.");
    const [first] = within(sheet).getAllByRole("button", {
      name: "Remove this photo of Jeff",
    });
    fireEvent.click(first as HTMLElement);
    expect(box.calls.some((c) => c.method === "DELETE")).toBe(false);
    fireEvent.click(
      within(sheet).getByRole("button", {
        name: "Tap again to remove this photo of Jeff",
      }),
    );
    await waitFor(() => expect(sheet).toHaveTextContent("Their face · 2 of 5 photos"));
    expect(box.calls.find((c) => c.method === "DELETE")?.path).toBe(
      "/api/growbot/voices/v-jeff/photos/13",
    );
  });

  it("keeps only as many photos as there is room for, and hides Add when full", async () => {
    const box = serve([voice({ photo_ids: [4, 3, 2, 1] })]);
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: /^Jeff —/ }));
    const sheet = screen.getByRole("dialog", { name: "Jeff" });
    const files = ["a", "b"].map((n) => new File([n], `${n}.jpg`, { type: "image/jpeg" }));
    fireEvent.change(within(sheet).getByLabelText("Photos of Jeff"), {
      target: { files },
    });
    expect(await within(sheet).findByRole("alert")).toHaveTextContent(
      "A person keeps 5 photos, so only the first 1 was tried.",
    );
    expect(box.calls.filter((c) => c.method === "POST")).toHaveLength(1);
    await waitFor(() => expect(sheet).toHaveTextContent("Their face · 5 of 5 photos"));
    expect(within(sheet).queryByRole("button", { name: /Add/ })).toBeNull();
  });

  it("shows the box's words for a photo with no face, keeping the others", async () => {
    serve([voice({ photo_at: null, photo_ids: [] })], {
      [-1]: [422, "There's no face in that photo."],
    });
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: /^Jeff —/ }));
    const sheet = screen.getByRole("dialog", { name: "Jeff" });
    const files = ["a", "b"].map((n) => new File([n], `${n}.jpg`, { type: "image/jpeg" }));
    fireEvent.change(within(sheet).getByLabelText("Photos of Jeff"), {
      target: { files },
    });
    expect(await within(sheet).findByRole("alert")).toHaveTextContent(
      "Photo 1: There's no face in that photo.",
    );
    // The first had no face; the second was still sent and kept.
    await waitFor(() => expect(sheet).toHaveTextContent("Their face · 1 of 5 photos"));
  });

  it("renames, showing the box's refusal and saving nothing", async () => {
    serve([voice()]);
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: /^Jeff —/ }));
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    const sheet = screen.getByRole("dialog", { name: "Rename Jeff" });
    const field = within(sheet).getByRole("textbox", { name: "Their name" });
    fireEvent.change(field, { target: { value: "Jeff!" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    expect(await within(sheet).findByRole("alert")).toHaveTextContent(
      "Names are letters and digits. Nothing was saved.",
    );
    fireEvent.change(field, { target: { value: "Tamsin" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    await screen.findByRole("dialog", { name: "Tamsin" });
    expect(screen.getByTestId("said")).toHaveTextContent("Renamed Jeff to Tamsin.");
  });

  it("adds a person from three lines read aloud, sending each as a WAV sample on Save", async () => {
    const box = serve([voice()]);
    const { mic, start, speak } = fakeMic();
    render(<Harness record={start} />);
    await screen.findByRole("button", { name: /^Jeff —/ });
    fireEvent.click(screen.getByRole("button", { name: "Add a person" }));
    const sheet = screen.getByRole("dialog", { name: "Add a person" });
    fireEvent.change(within(sheet).getByRole("textbox", { name: "Their name" }), {
      target: { value: "Tamsin" },
    });
    const save = within(sheet).getByRole("button", { name: "Save voice" });
    expect(save).toBeDisabled();

    await readLine(speak, 1);
    expect(sheet).toHaveTextContent(`Caught · ${NEED_S.toFixed(1)} s of speech`);
    // Again redoes a caught line.
    fireEvent.click(within(sheet).getByRole("button", { name: "Read line 1 again" }));
    await readLine(speak, 1);
    await readLine(speak, 2);
    await readLine(speak, 3);
    expect(within(sheet).getByText("All three lines caught.")).toBeInTheDocument();
    expect(mic.live).toBe(0);
    expect(save).toBeEnabled();
    expect(box.calls.some((c) => c.method === "POST")).toBe(false);

    fireEvent.click(save);
    await waitFor(() =>
      expect(screen.getByTestId("said")).toHaveTextContent(
        "Every persona knows Tamsin's voice now — 3 samples.",
      ),
    );
    const posts = box.calls.filter((c) => c.method === "POST");
    expect(posts.map((c) => c.path)).toEqual([
      "/api/growbot/voices",
      "/api/growbot/voices/v-new/samples",
      "/api/growbot/voices/v-new/samples",
      "/api/growbot/voices/v-new/samples",
    ]);
    expect(posts[0]?.body).toEqual({ name: "Tamsin" });
    expect(posts.slice(1).map((c) => c.type)).toEqual(["audio/wav", "audio/wav", "audio/wav"]);
    // The first take of line 1 was redone, so takes 2, 3 and 4 went up.
    const sent = await Promise.all(posts.slice(1).map((c) => blobText(c.body)));
    expect(sent).toEqual(["take 2", "take 3", "take 4"]);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(await screen.findByRole("button", { name: /^Tamsin —/ })).toBeInTheDocument();
  });

  it("shows the box's words on a refused line, and sends only that line again", async () => {
    const tooShort = "That was too short to learn a voice from. Read the whole line.";
    const box = serve([voice({ id: "v-quorra", name: "Quorra", samples: 4 })], {
      2: [422, tooShort],
    });
    const { start, speak } = fakeMic();
    render(<Harness record={start} initial={{ kind: "record", mode: "more", id: "v-quorra" }} />);
    const sheet = await screen.findByRole("dialog", {
      name: "More of Quorra's voice",
    });
    expect(sheet).toHaveTextContent("Three more lines go with the 4 samples already kept.");
    await readLine(speak, 1);
    await readLine(speak, 2);
    await readLine(speak, 3);
    fireEvent.click(within(sheet).getByRole("button", { name: "Save voice" }));
    expect(await within(sheet).findByText(tooShort)).toBeInTheDocument();
    expect(within(sheet).getAllByText(/^Saved ·/)).toHaveLength(2);
    expect(within(sheet).getByRole("button", { name: "Save voice" })).toBeDisabled();

    await readLine(speak, 2);
    fireEvent.click(within(sheet).getByRole("button", { name: "Save voice" }));
    await waitFor(() =>
      expect(screen.getByTestId("said")).toHaveTextContent("Quorra: 7 samples now."),
    );
    const sent = box.calls.filter((c) => c.method === "POST");
    expect(sent).toHaveLength(4);
    expect(await blobText(sent[3]?.body)).toBe("take 4");
    expect(screen.getByRole("dialog", { name: "Quorra" })).toBeInTheDocument();
  });

  it("stops at the first line the box can't print, saying why", async () => {
    const down = "The speech service can't make voiceprints right now.";
    const box = serve([voice()], { 1: [503, down] });
    const { start, speak } = fakeMic();
    render(<Harness record={start} initial={{ kind: "record", mode: "redo", id: "v-jeff" }} />);
    const sheet = await screen.findByRole("dialog", { name: "Re-record Jeff" });
    await readLine(speak, 1);
    await readLine(speak, 2);
    await readLine(speak, 3);
    fireEvent.click(within(sheet).getByRole("button", { name: "Save voice" }));
    expect(await within(sheet).findByText(down)).toBeInTheDocument();
    // The old prints stay: a re-record clears them only once all three new lines are kept.
    const changes = box.calls.filter((c) => c.method !== "GET");
    expect(changes.map((c) => `${c.method} ${c.path}`)).toEqual([
      "POST /api/growbot/voices/v-jeff/samples",
    ]);
    // The take wasn't the line's fault, so Save tries it again with no re-reading.
    expect(within(sheet).getByRole("button", { name: "Save voice" })).toBeEnabled();
    expect(within(sheet).getByRole("button", { name: "Cancel" })).toBeEnabled();
  });

  it("re-records by keeping the new lines first, then clearing the rest", async () => {
    const box = serve([voice()]);
    const { start, speak } = fakeMic();
    render(<Harness record={start} initial={{ kind: "record", mode: "redo", id: "v-jeff" }} />);
    const sheet = await screen.findByRole("dialog", { name: "Re-record Jeff" });
    await readLine(speak, 1);
    await readLine(speak, 2);
    await readLine(speak, 3);
    fireEvent.click(within(sheet).getByRole("button", { name: "Save voice" }));
    await waitFor(() =>
      expect(box.calls.filter((c) => c.method === "DELETE").map((c) => c.path)).toEqual([
        "/api/growbot/voices/v-jeff/samples?keep_newest=3",
      ]),
    );
    const changes = box.calls.filter((c) => c.method !== "GET").map((c) => c.method);
    expect(changes).toEqual(["POST", "POST", "POST", "DELETE"]);
  });

  it("won't keep a line too short to learn from, and says so", async () => {
    serve([voice()]);
    const { start, speak } = fakeMic();
    render(<Harness record={start} initial={{ kind: "record", mode: "more", id: "v-jeff" }} />);
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("button", { name: "Record line 1" }));
    await within(sheet).findByRole("button", { name: "Stop" });
    await speak(0.8);
    fireEvent.click(within(sheet).getByRole("button", { name: "Stop" }));
    expect(within(sheet).getByRole("alert")).toHaveTextContent(
      "Only 0.8 s of speech came through — read the whole line",
    );
    expect(within(sheet).getByRole("button", { name: "Record line 1" })).toBeInTheDocument();
  });

  it("says when the mic is blocked", async () => {
    serve([voice()]);
    const { mic, start } = fakeMic();
    mic.deny = true;
    render(<Harness record={start} initial={{ kind: "record", mode: "more", id: "v-jeff" }} />);
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("button", { name: "Record line 1" }));
    expect(await within(sheet).findByRole("alert")).toHaveTextContent(
      "Microphone blocked — allow it in the browser to record a voice.",
    );
  });

  it("turns the mic off when the sheet closes mid-line", async () => {
    serve([voice()]);
    const { mic, start, speak } = fakeMic();
    render(<Harness record={start} initial={{ kind: "record", mode: "more", id: "v-jeff" }} />);
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("button", { name: "Record line 1" }));
    await within(sheet).findByRole("button", { name: "Stop" });
    await speak(1);
    expect(mic.live).toBe(1);
    fireEvent.click(within(sheet).getByRole("button", { name: "Cancel" }));
    expect(mic.live).toBe(0);
    expect(mic.cancels).toBe(1);
    expect(screen.getByRole("dialog", { name: "Jeff" })).toBeInTheDocument();
  });

  it("shows a taken name's refusal and keeps the lines read", async () => {
    const box = serve([voice()]);
    const { start, speak } = fakeMic();
    render(<Harness record={start} initial={{ kind: "record", mode: "add" }} />);
    const sheet = await screen.findByRole("dialog", { name: "Add a person" });
    const field = within(sheet).getByRole("textbox", { name: "Their name" });
    fireEvent.change(field, { target: { value: "Jeff" } });
    await readLine(speak, 1);
    await readLine(speak, 2);
    await readLine(speak, 3);
    fireEvent.click(within(sheet).getByRole("button", { name: "Save voice" }));
    expect(await within(sheet).findByRole("alert")).toHaveTextContent(
      "There's already a voice called Jeff. Nothing was saved.",
    );
    expect(within(sheet).getAllByText(/^Caught ·/)).toHaveLength(3);
    fireEvent.change(field, { target: { value: "Quorra" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save voice" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(box.calls.filter((c) => c.path.endsWith("/samples"))).toHaveLength(3);
  });

  it("flags a name with characters the box won't take", async () => {
    serve([]);
    render(<Harness record={fakeMic().start} initial={{ kind: "record", mode: "add" }} />);
    const sheet = await screen.findByRole("dialog", { name: "Add a person" });
    fireEvent.change(within(sheet).getByRole("textbox", { name: "Their name" }), {
      target: { value: "Tam<sin>" },
    });
    expect(within(sheet).getByRole("alert")).toHaveTextContent(
      "A name can have letters, digits, spaces and ' - . only.",
    );
  });
});
