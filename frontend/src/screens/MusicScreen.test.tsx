import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type GeneratedMusicOut, type ImageSettings, api } from "../api/client";
import { clearLastValues, readLastValue, setLastValueOwner, writeLastValue } from "../lastValue";
import { MOODS, MusicScreen } from "./MusicScreen";

function track(over: Partial<GeneratedMusicOut>): GeneratedMusicOut {
  return {
    id: "t1",
    prompt: "derelict hull, metallic creaks, sparse piano",
    durationS: 180,
    bpm: 60,
    keyscale: "A minor",
    timesignature: "3",
    seed: 88120417,
    model: "ace-step-1.5-turbo",
    renderSeconds: 112,
    createdAt: new Date().toISOString(),
    lyrics: "",
    language: "en",
    mediaType: "audio/mpeg",
    loopBars: null,
    title: "",
    starred: false,
    tags: [],
    inLibrary: true,
    cover: false,
    ...over,
  };
}

type Yue2 = "absent" | "probe" | "missing" | "ready";

function settings(musicEnabled: boolean, xlEnabled = true, yue2: Yue2 = "absent"): ImageSettings {
  const yue2Row = {
    id: "yue2-3b",
    label: "YuE2 3B · music",
    kind: "music",
    enabled: yue2 === "ready" || yue2 === "probe",
    recommended: false,
    size_gb: 8.1,
    disk_gb: yue2 === "ready" || yue2 === "probe" ? 8.1 : null,
    vram_gb: 10,
    note: "",
    probe_only: yue2 === "probe",
  };
  return {
    enabled: true,
    reachable: true,
    memory: { total_gb: 128, free_gb: 96 },
    models: [
      {
        id: "ace-step-1.5-turbo",
        label: "ACE-Step 1.5 turbo · music",
        kind: "music",
        enabled: musicEnabled,
        recommended: true,
        size_gb: 9.3,
        disk_gb: musicEnabled ? 9.3 : null,
        vram_gb: 6,
        note: "",
      },
      {
        id: "ace-step-1.5-xl-turbo",
        label: "ACE-Step 1.5 XL · music",
        kind: "music",
        enabled: xlEnabled,
        recommended: true,
        size_gb: 18.5,
        disk_gb: xlEnabled ? 18.5 : null,
        vram_gb: 19,
        note: "",
      },
      ...(yue2 === "absent" ? [] : [yue2Row]),
    ],
  };
}

const noop = () => {};

function doneJob(t: unknown) {
  return { id: "job1", state: "done", step: 8, total: 8, errorStatus: null, error: null, track: t };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

interface Stub {
  library?: GeneratedMusicOut[];
  installed?: boolean;
  xlInstalled?: boolean;
  yue2?: Yue2;
  /** Model ids switched off in Settings. */
  off?: string[];
  generate?: () => Response;
  cover?: () => Response;
  title?: () => Response;
}

// A stubbed transport so the library, the gate and the render are deterministic. It
// records every call so a test can read back what the form sent.
// The render requests the screen sent, in order.
function jobBodies(fetchMock: ReturnType<typeof stubFetch>): Array<{ freeLlm?: boolean }> {
  return fetchMock.mock.calls
    .filter(([input, init]) => {
      const path = String(input instanceof Request ? input.url : input);
      return path.endsWith("/api/music/jobs") && init?.method === "POST";
    })
    .map(([, init]) => JSON.parse(String(init?.body)) as { freeLlm?: boolean });
}

function stubFetch({
  library = [],
  installed = true,
  xlInstalled = true,
  yue2 = "absent",
  off = [],
  generate,
  cover,
  title,
}: Stub) {
  const m = vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input instanceof Request ? input.url : input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (path.endsWith("/api/settings/image") && method === "GET") {
      const s = settings(installed, xlInstalled, yue2);
      return jsonResponse({
        ...s,
        models: s.models.map((x) => ({ ...x, off: off.includes(x.id) })),
      });
    }
    if (path.endsWith("/api/music/generated") && method === "GET") return jsonResponse(library);
    if (path.endsWith("/api/music/jobs") && method === "POST") {
      // `generate` answers as the render would; a success comes back as an already-done job.
      const res = generate ? generate() : jsonResponse(track({ id: "new", seed: 555111222 }));
      if (!res.ok) return res;
      return jsonResponse(doneJob(await res.json()), 202);
    }
    if (path.endsWith("/api/music/assist/frame") && method === "POST") {
      return jsonResponse({ bpm: 66, keyscale: "E minor" });
    }
    if (path.endsWith("/api/music/assist") && method === "POST") {
      const body = JSON.parse(String(init?.body));
      return jsonResponse({
        text: `${body.mode} ${body.field}${body.change ? `: ${body.change}` : ""}`,
      });
    }
    if (/\/api\/music\/generated\/[^/]+\/loop$/.test(path) && method === "POST") {
      const bars = JSON.parse(String(init?.body)).bars;
      const made = track({ id: "loop1", loopBars: bars ?? 64, mediaType: "audio/flac" });
      return jsonResponse({ track: made, seamOk: true }, 201);
    }
    if (/\/api\/music\/generated\/[^/]+\/cover\/(paint|edit)$/.test(path) && method === "POST") {
      if (cover) return cover();
      return new Response(new Blob(["PNG"], { type: "image/png" }), { status: 200 });
    }
    if (/\/api\/music\/generated\/[^/]+\/cover$/.test(path) && method === "PUT") {
      const id = path.split("/").slice(-2)[0] ?? "";
      const was = library.find((t) => t.id === id) ?? track({ id });
      return jsonResponse({ ...was, cover: true });
    }
    if (/\/api\/music\/generated\/[^/]+\/title$/.test(path) && method === "POST") {
      const id = path.split("/").slice(-2)[0] ?? "";
      if (title) return title();
      const was = library.find((t) => t.id === id) ?? track({ id });
      return jsonResponse({ ...was, title: was.title || "Moonlit Hull" });
    }
    if (/\/api\/music\/generated\/[^/]+\/cover$/.test(path) && method === "GET") {
      return new Response(new Blob(["PNG"], { type: "image/png" }), { status: 200 });
    }
    if (/\/api\/music\/generated\/[^/]+$/.test(path) && method === "PATCH") {
      const id = path.split("/").pop() ?? "";
      const was = library.find((t) => t.id === id) ?? track({ id });
      return jsonResponse({ ...was, ...JSON.parse(String(init?.body)) });
    }
    if (/\/api\/music\/generated\/[^/]+$/.test(path) && method === "DELETE") {
      return new Response(null, { status: 204 });
    }
    if (/\/api\/music\/generated\/[^/]+\/audio$/.test(path) && method === "GET") {
      return new Response(new Blob(["ID3"], { type: "audio/mpeg" }), { status: 200 });
    }
    throw new Error(`Unexpected fetch: ${method} ${path}`);
  });
  vi.stubGlobal("fetch", m);
  return m;
}

// The library is its own tab: open it, then find a row.
async function libraryRow(name: RegExp | string = /^Open Derelict hull/): Promise<HTMLElement> {
  fireEvent.click(screen.getByRole("tab", { name: /^Songs/ }));
  return screen.findByRole("button", { name });
}

function promptField(): HTMLTextAreaElement {
  return screen.getByLabelText("style & mood") as HTMLTextAreaElement;
}

describe("MusicScreen", () => {
  beforeEach(() => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("opens a chat song's page as it comes up, though the song is not in the library", async () => {
    stubFetch({ library: [track({ id: "old" })] });
    const chatSong = track({ id: "chat1", title: "Saturday Morning", inLibrary: false });
    const get = vi.spyOn(api, "getGeneratedMusic").mockResolvedValue(chatSong);
    const consumed = vi.fn();
    render(
      <MusicScreen
        onClose={noop}
        onOpenModels={noop}
        openSong="chat1"
        onOpenSongConsumed={consumed}
      />,
    );
    expect(await screen.findByRole("button", { name: "‹ Songs" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Saturday Morning" })).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("chat1");
    expect(consumed).toHaveBeenCalled();
  });

  it("opens the shelf on the last visit's tracks, then keeps the fresh list", async () => {
    setLastValueOwner("owner-1");
    writeLastValue("music.library", [track({ id: "kept", title: "Kept Song" })]);
    stubFetch({ library: [track({ id: "new", title: "New Song" })] });
    try {
      render(<MusicScreen onClose={noop} onOpenModels={noop} />);
      // Counted on the first paint, before the box has answered.
      expect(screen.getByRole("tab", { name: /^Songs\s*1$/ })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("tab", { name: /^Songs/ }));
      expect(screen.getByText("Kept Song")).toBeInTheDocument();

      expect(await screen.findByText("New Song")).toBeInTheDocument();
      expect(screen.queryByText("Kept Song")).toBeNull();
      expect(readLastValue<{ id: string }[]>("music.library")?.value.map((t) => t.id)).toEqual([
        "new",
      ]);
    } finally {
      clearLastValues();
      setLastValueOwner(null);
    }
  });

  it("a mood preset fills the tags, tempo, key and time signature", async () => {
    stubFetch({});
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Combat" }));
    expect(promptField().value).toMatch(/^epic action combat music, aggressive, /);
    expect(promptField().value).not.toMatch(/bpm|minor|major/i);
    expect((screen.getByLabelText("tempo") as HTMLInputElement).value).toBe("140");
    expect((screen.getByLabelText("key") as HTMLSelectElement).value).toBe("E minor");
    expect(screen.getByRole("button", { name: "4/4" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Combat" })).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByRole("button", { name: "Derelict" }));
    expect((screen.getByLabelText("tempo") as HTMLInputElement).value).toBe("60");
    expect(screen.getByRole("button", { name: "3/4" })).toHaveAttribute("aria-pressed", "true");

    // Touching a filled field makes the form the owner's own again.
    fireEvent.change(promptField(), { target: { value: "derelict hull, choir" } });
    expect(screen.getByRole("button", { name: "Custom" })).toHaveAttribute("aria-pressed", "true");
  });

  it("a render sends the form, joins the library and shows its meta", async () => {
    const made = track({
      id: "new",
      prompt: "calm space, ambient",
      durationS: 60,
      bpm: 72,
      keyscale: "D minor",
      timesignature: "4",
      seed: 555111222,
      renderSeconds: 41,
    });
    const m = stubFetch({
      library: [track({ id: "old" })],
      generate: () => jsonResponse(made),
      title: () => jsonResponse({ ...made, title: "Moonlit Hull" }),
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await waitFor(() =>
      expect(screen.getByRole("tab", { name: /^Songs\s*1$/ })).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Calm space" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));

    await waitFor(() => expect(screen.getByText(/rendered in 41 s/)).toBeInTheDocument());
    expect(
      screen.getByText(
        "1 min · 72 BPM · D minor · 4/4 · seed 555111222 · ACE-Step 1.5 turbo · rendered in 41 s",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /^Songs\s*2$/ })).toBeInTheDocument();
    // Named once it lands, by its own request, and only if the owner hasn't named it.
    expect(await libraryRow("Open Moonlit Hull")).toBeInTheDocument();
    const named = m.mock.calls.find(([input]) => String(input).endsWith("/new/title"));
    expect(JSON.parse(String(named?.[1]?.body))).toEqual({ onlyIfUnnamed: true, keep: true });

    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      prompt: MOODS[0]?.tags.join(", "),
      durationS: 60,
      bpm: 72,
      keyscale: "D minor",
      timesignature: "4",
      seed: null,
      lyrics: "",
      language: null,
      model: null,
    });
  });

  it("leaves the tempo and key to the server when they're blank", async () => {
    const m = stubFetch({});
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.change(promptField(), { target: { value: "lofi, rain" } });
    fireEvent.click(screen.getByRole("button", { name: "2 min" }));
    fireEvent.click(screen.getByRole("button", { name: "6/8" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await waitFor(() => expect(m.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      prompt: "lofi, rain",
      durationS: 120,
      bpm: null,
      keyscale: null,
      timesignature: "6",
      seed: null,
      lyrics: "",
      language: null,
      model: null,
    });
  });

  it("Lyrics sends the words and their language, and needs words to render", async () => {
    const m = stubFetch({});
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.change(promptField(), { target: { value: "folk, female vocals" } });
    fireEvent.click(screen.getByRole("button", { name: "Lyrics" }));
    expect(screen.getByRole("button", { name: "Render track" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("lyrics"), {
      target: { value: "  [verse]\nthe road home  " },
    });
    fireEvent.change(screen.getByLabelText("sung in"), { target: { value: "fr" } });
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await waitFor(() => expect(m.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    const body = JSON.parse(String(post?.[1]?.body));
    expect([body.lyrics, body.language]).toEqual(["[verse]\nthe road home", "fr"]);
  });

  it("auto length sizes the track from the lyrics, and leaves with Instrumental", async () => {
    const m = stubFetch({});
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    expect(screen.queryByRole("button", { name: "auto" })).not.toBeInTheDocument();
    fireEvent.change(promptField(), { target: { value: "children's song, female vocal" } });
    fireEvent.click(screen.getByRole("button", { name: "Lyrics" }));
    const lines = Array.from({ length: 16 }, (_, i) => `line ${i}`);
    fireEvent.change(screen.getByLabelText("lyrics"), {
      target: {
        value: ["[Verse]", ...lines.slice(0, 8), "[Chorus]", ...lines.slice(8)].join("\n"),
      },
    });
    fireEvent.click(screen.getByRole("button", { name: "auto" }));
    // 16 lines x 2 bars + 2 tags + 4 bars = 38 bars of 4/4 at 90 BPM: 101 s, so 110 s.
    expect(screen.getByText("auto: 1:50 for these lyrics")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await waitFor(() => expect(m.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body)).durationS).toBe(110);
    fireEvent.click(screen.getByRole("button", { name: "Instrumental" }));
    expect(screen.queryByRole("button", { name: "auto" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1 min" })).toHaveAttribute("aria-pressed", "true");
  });

  it("the XL switch sends the XL model, and Reuse of an XL track keeps it", async () => {
    const m = stubFetch({ library: [track({ id: "x1", model: "ace-step-1.5-xl-turbo" })] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.change(promptField(), { target: { value: "orchestral" } });
    fireEvent.click(screen.getByRole("button", { name: "XL" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await waitFor(() => expect(m.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body)).model).toBe("ace-step-1.5-xl-turbo");

    fireEvent.click(screen.getByRole("button", { name: "Standard" }));
    await waitFor(() => expect(screen.getByText(/rendered in/)).toBeInTheDocument());
    // The library's last row is the XL track the stub started with.
    fireEvent.click(screen.getByRole("tab", { name: /^Songs/ }));
    const rows = await screen.findAllByRole("button", { name: /^Open Derelict hull/ });
    fireEvent.click(rows[rows.length - 1] as HTMLElement);
    // A row opens its song page under Songs.
    const pane = screen.getByRole("region", { name: /^Derelict hull/ });
    expect(within(pane).getByText(/ACE-Step 1\.5 XL turbo/)).toBeInTheDocument();
    fireEvent.click(within(pane).getByRole("button", { name: "Reuse" }));
    expect(screen.getByRole("button", { name: "XL" })).toHaveAttribute("aria-pressed", "true");
  });

  it("New seed links the new take to its song, and the page lists Versions and More", async () => {
    const m = stubFetch({ library: [track({ id: "x1" })] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("tab", { name: /^Songs/ }));
    fireEvent.click(await libraryRow());
    const pane = screen.getByRole("region", { name: /^Derelict hull/ });
    expect(within(pane).getByRole("tab", { name: "Versions" })).toBeInTheDocument();
    expect(within(pane).getByRole("tab", { name: "More" })).toBeInTheDocument();
    expect(within(pane).getByRole("tab", { name: "Details" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    fireEvent.click(within(pane).getByRole("button", { name: /New seed/ }));
    await waitFor(() => expect(m.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    const body = JSON.parse(String(post?.[1]?.body));
    expect([body.sourceId, body.seed]).toEqual(["x1", null]);
  });

  it("YuE2 is not offered while it is probe-only, nor on a box without it", async () => {
    stubFetch({ yue2: "probe" });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "XL" })).toBeEnabled());
    expect(screen.queryByRole("button", { name: "YuE2" })).toBeNull();
  });

  it("YuE2 takes a maximum with auto first, hints for tempo and key, and no metre", async () => {
    const m = stubFetch({ yue2: "ready" });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.change(promptField(), { target: { value: "warm piano pop" } });
    fireEvent.click(await screen.findByRole("button", { name: "YuE2" }));
    expect(screen.getByRole("button", { name: "auto" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("button", { name: "custom" })).toBeNull();
    expect(screen.getByText(/this is the most it may run/)).toBeInTheDocument();
    expect(screen.getByText("a hint, written into the prompt")).toBeInTheDocument();
    expect(screen.getByLabelText("key (a hint)")).toBeInTheDocument();
    expect(screen.getByText("time signature").closest(".murow")).toHaveAttribute("hidden");
    fireEvent.click(screen.getByRole("button", { name: "Lyrics" }));
    const sung = screen.getByLabelText("sung in") as HTMLSelectElement;
    expect([...sung.options].map((o) => o.value)).toEqual(["en", "zh"]);
    fireEvent.change(screen.getByLabelText("lyrics"), { target: { value: "[verse]\nhello" } });
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await waitFor(() => expect(m.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    const body = JSON.parse(String(post?.[1]?.body));
    expect([body.model, body.durationS, body.language]).toEqual(["yue2-3b", null, "en"]);
  });

  it("YuE2 is offered but disabled until it is downloaded, pointing to Settings", async () => {
    stubFetch({ yue2: "missing" });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "YuE2" })).toBeDisabled());
    expect(screen.getByText(/Download it in Settings/)).toBeInTheDocument();
  });

  it("Reuse of a YuE2 song keeps YuE2, lets it choose its length again, and offers no Loop", async () => {
    stubFetch({
      yue2: "ready",
      library: [track({ id: "y1", model: "yue2-3b", durationS: 187.4 })],
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await screen.findByRole("button", { name: "YuE2" });
    fireEvent.click(screen.getByRole("tab", { name: /^Songs/ }));
    fireEvent.click(await libraryRow());
    const pane = screen.getByRole("region", { name: /^Derelict hull/ });
    expect(within(pane).getByText(/YuE2 3B/)).toBeInTheDocument();
    expect(within(pane).queryByRole("button", { name: "Loop" })).toBeNull();
    fireEvent.click(within(pane).getByRole("button", { name: "Reuse" }));
    expect(screen.getByRole("button", { name: "YuE2" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "auto" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByLabelText("custom length in minutes")).toBeNull();
  });

  it("YuE2 keeps auto through Instrumental, and leaving it for Standard keeps a length", async () => {
    const m = stubFetch({ yue2: "ready" });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.change(promptField(), { target: { value: "warm piano" } });
    fireEvent.click(await screen.findByRole("button", { name: "YuE2" }));
    fireEvent.click(screen.getByRole("button", { name: "Lyrics" }));
    fireEvent.click(screen.getByRole("button", { name: "Instrumental" }));
    expect(screen.getByRole("button", { name: "auto" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Standard" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await waitFor(() => expect(m.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    const body = JSON.parse(String(post?.[1]?.body));
    expect([body.model, body.durationS]).toEqual([null, 60]);
  });

  it("XL is offered but disabled until its weights are on the box", async () => {
    stubFetch({ xlInstalled: false });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "XL" })).toBeDisabled());
    expect(screen.getByText(/Ops → Update fetches it/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Standard" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("an XL render refused for missing weights drops back to Standard, unlocked", async () => {
    stubFetch({
      generate: () =>
        jsonResponse(
          { detail: "The music model (ACE-Step 1.5 XL) isn't downloaded on this box yet." },
          400,
        ),
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.change(promptField(), { target: { value: "orchestral" } });
    fireEvent.click(await screen.findByRole("button", { name: "XL" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "XL" })).toBeDisabled());
    expect(screen.getByRole("button", { name: "Standard" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: "Render track" })).toBeEnabled();
    expect(screen.queryByLabelText("Music model not installed")).toBeNull();
  });

  it("a YuE2 render that finds it gone falls back to Standard, sized from the lyrics", async () => {
    let calls = 0;
    const m = stubFetch({
      yue2: "ready",
      generate: () => {
        calls += 1;
        return calls === 1
          ? jsonResponse({ detail: "The music model (YuE2 3B) isn't downloaded on this box." }, 400)
          : jsonResponse(track({ id: "ok", seed: 999 }));
      },
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.change(promptField(), { target: { value: "warm piano pop" } });
    fireEvent.click(await screen.findByRole("button", { name: "YuE2" }));
    fireEvent.click(screen.getByRole("button", { name: "Lyrics" }));
    fireEvent.change(screen.getByLabelText("lyrics"), {
      target: { value: Array(12).fill("a line of words to sing here").join("\n") },
    });
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "YuE2" })).toBeDisabled());
    expect(screen.getByRole("button", { name: "Standard" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(
      within(await screen.findByRole("alert")).getByRole("button", { name: /Try again/ }),
    );
    await waitFor(() => expect(jobBodies(m)).toHaveLength(2));
    const retry = jobBodies(m)[1] as { model?: string | null; durationS?: number | null };
    expect(retry.model).toBeNull();
    expect(typeof retry.durationS).toBe("number");
    expect(retry.durationS).toBeGreaterThan(0);
  });

  it("a YuE2 cap ACE-Step has no preset for comes back as a custom length", async () => {
    stubFetch({ yue2: "ready" });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await screen.findByRole("button", { name: "YuE2" }));
    fireEvent.click(screen.getByRole("button", { name: "6 min" }));
    fireEvent.click(screen.getByRole("button", { name: "Standard" }));
    expect(screen.getByRole("button", { name: "custom" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText("custom length in minutes")).toHaveValue(6);
  });

  it("switching back to Instrumental sends no lyrics", async () => {
    const m = stubFetch({});
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.change(promptField(), { target: { value: "ambient" } });
    fireEvent.click(screen.getByRole("button", { name: "Lyrics" }));
    fireEvent.change(screen.getByLabelText("lyrics"), { target: { value: "la la" } });
    fireEvent.click(screen.getByRole("button", { name: "Instrumental" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await waitFor(() => expect(m.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body)).lyrics).toBe("");
  });

  it("the writing help drafts the style, changes it by direction, and Undo puts it back", async () => {
    const m = stubFetch({});
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    // Expand and Change need words to work on.
    expect(screen.getByRole("button", { name: "Expand my style" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Change my style" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Random style" }));
    await waitFor(() => expect(promptField().value).toBe("random style"));

    fireEvent.click(screen.getByRole("button", { name: "Change my style" }));
    const change = screen.getByLabelText("What to change in the style");
    expect(screen.getByRole("button", { name: "Change the style" })).toBeDisabled();
    fireEvent.change(change, { target: { value: "darker" } });
    fireEvent.click(screen.getByRole("button", { name: "Change the style" }));
    await waitFor(() => expect(promptField().value).toBe("edit style: darker"));
    const sent = m.mock.calls
      .filter(([u]) => String(u).endsWith("/api/music/assist"))
      .map(([, i]) => JSON.parse(String(i?.body)));
    expect(sent[1]).toMatchObject({
      field: "style",
      mode: "edit",
      change: "darker",
      style: "random style",
    });

    fireEvent.click(screen.getByRole("button", { name: "Undo the style draft" }));
    expect(promptField().value).toBe("random style");

    // A hand edit after a draft retires Undo, so it can't wipe the edit.
    fireEvent.click(screen.getByRole("button", { name: "Random style" }));
    await waitFor(() => expect(promptField().value).toBe("random style"));
    fireEvent.change(promptField(), { target: { value: "random style, harp" } });
    expect(screen.queryByRole("button", { name: "Undo the style draft" })).toBeNull();
  });

  it("custom length takes minutes up to 8, and the render sends seconds", async () => {
    const m = stubFetch({});
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.change(promptField(), { target: { value: "game score" } });
    fireEvent.click(screen.getByRole("button", { name: "custom" }));
    const minutes = screen.getByLabelText("custom length in minutes") as HTMLInputElement;
    expect(minutes.value).toBe("6");
    // On the way to 1.5 the box reads 1, a preset's length: it stays open.
    fireEvent.change(minutes, { target: { value: "1" } });
    expect(screen.getByLabelText("custom length in minutes")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1 min" })).toHaveAttribute("aria-pressed", "false");
    fireEvent.change(minutes, { target: { value: "12" } });
    // Past the cap is held at 8 min, and leaving the box says so.
    expect(screen.getByText(/standard · 8 min ·/)).toBeInTheDocument();
    fireEvent.blur(minutes);
    expect(minutes.value).toBe("8");
    fireEvent.change(minutes, { target: { value: "7.5" } });
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await waitFor(() => expect(m.mock.calls.some(([, i]) => i?.method === "POST")).toBe(true));
    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body)).durationS).toBe(450);
  });

  it("Suggest tempo & key fills both from the style and lyrics", async () => {
    const m = stubFetch({});
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    const suggest = screen.getByRole("button", { name: /Suggest tempo & key/ });
    expect(suggest).toBeDisabled();
    fireEvent.change(promptField(), { target: { value: "goth, female vocal" } });
    fireEvent.click(suggest);
    await waitFor(() =>
      expect((screen.getByLabelText("tempo") as HTMLInputElement).value).toBe("66"),
    );
    expect((screen.getByLabelText("key") as HTMLSelectElement).value).toBe("E minor");
    const post = m.mock.calls.find(([u]) => String(u).endsWith("/api/music/assist/frame"));
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      style: "goth, female vocal",
      lyrics: "",
    });
  });

  it("lyrics help sends the form's language and length, auto as null", async () => {
    const m = stubFetch({});
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Lyrics" }));
    fireEvent.click(screen.getByRole("button", { name: "auto" }));
    fireEvent.click(screen.getByRole("button", { name: "Random lyrics" }));
    await waitFor(() =>
      expect((screen.getByLabelText("lyrics") as HTMLTextAreaElement).value).toBe("random lyrics"),
    );
    const post = m.mock.calls.find(([u]) => String(u).endsWith("/api/music/assist"));
    expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({
      field: "lyrics",
      mode: "random",
      language: "en",
      duration_s: null,
      timesignature: "4",
    });
  });

  it("Loop offers short cells and Longest, and Longest sends no bar count", async () => {
    const m = stubFetch({ library: [track({ id: "song" })] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await libraryRow());
    fireEvent.click(screen.getByRole("button", { name: "Loop" }));
    for (const name of ["4 bars", "8 bars", "16 bars", "32 bars", "Longest"]) {
      expect(screen.getByRole("button", { name })).toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole("button", { name: "Longest" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Longest" })).toBeNull());
    const post = m.mock.calls.find(([u]) => String(u).endsWith("/api/music/generated/song/loop"));
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ bars: null });
  });

  it("Reuse of a sung track brings back its lyrics, and the sheet shows them", async () => {
    stubFetch({ library: [track({ id: "s1", lyrics: "[chorus]\nhold on", language: "ja" })] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await libraryRow());
    expect(screen.getByText(/vocals · Japanese/)).toBeInTheDocument();
    // The words sit on the song page's Details tab, beside the prompt.
    fireEvent.click(screen.getByRole("tab", { name: "Details" }));
    expect(screen.getByText(/hold on/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Reuse" }));
    expect(screen.getByRole("button", { name: "Lyrics" })).toHaveAttribute("aria-pressed", "true");
    expect((screen.getByLabelText("lyrics") as HTMLTextAreaElement).value).toBe(
      "[chorus]\nhold on",
    );
    expect((screen.getByLabelText("sung in") as HTMLSelectElement).value).toBe("ja");
  });

  it("shows Not installed with a no-terminal route to the model settings", async () => {
    stubFetch({ installed: false });
    const onOpenModels = vi.fn();
    render(<MusicScreen onClose={noop} onOpenModels={onOpenModels} />);
    await waitFor(() =>
      expect(
        screen.getByRole("heading", { name: "Music model not installed" }),
      ).toBeInTheDocument(),
    );
    expect(screen.getByText(/about a 9 GB download/)).toBeInTheDocument();
    expect(screen.getByText(/no terminal/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Render track" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Combat" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /Install music model/ }));
    expect(onOpenModels).toHaveBeenCalledTimes(1);
  });

  it("a render refused for missing weights switches to Not installed", async () => {
    stubFetch({
      generate: () =>
        jsonResponse(
          {
            detail:
              "The music model (ACE-Step 1.5) isn't downloaded on this box yet. Run Ops → " +
              "Update, or Download image model in Settings: it fetches it (~9 GB).",
          },
          400,
        ),
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Calm space" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    expect(
      await screen.findByRole("heading", { name: "Music model not installed" }),
    ).toBeInTheDocument();
  });

  it("looks at the library again after a failed render", async () => {
    const fetchMock = stubFetch({
      generate: () => new Response("gateway timeout", { status: 524 }),
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Combat" }));
    const listCalls = () =>
      fetchMock.mock.calls.filter(([input, init]) => {
        const path = String(input instanceof Request ? input.url : input);
        return path.endsWith("/api/music/generated") && (init?.method ?? "GET") === "GET";
      }).length;
    await waitFor(() => expect(listCalls()).toBe(1));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    await screen.findByRole("alert");
    await waitFor(() => expect(listCalls()).toBe(2));
  });

  it("a quiet re-check that overtakes the opening read still says music is off", async () => {
    stubFetch({ generate: () => new Response("gateway timeout", { status: 524 }) });
    vi.spyOn(api, "listGeneratedMusic")
      .mockImplementationOnce(() => new Promise(() => {}))
      .mockRejectedValue(new ApiError(404, "no music"));
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Combat" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));

    expect(await screen.findByText("music is off on this box")).toBeInTheDocument();
  });

  it("shows the no-room refusal's detail verbatim, with a retry", async () => {
    const detail =
      "Not enough free memory to render beside the loaded language model: 2.4 GB free above " +
      "the 6 GB floor, and a track needs about 6 GB. The language model was not touched.";
    let calls = 0;
    stubFetch({
      generate: () => {
        calls += 1;
        return calls === 1
          ? jsonResponse({ detail }, 503)
          : jsonResponse(track({ id: "ok", seed: 999 }));
      },
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Tension" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Not enough room to render")).toBeInTheDocument();
    expect(within(alert).getByText(detail)).toBeInTheDocument();
    fireEvent.click(within(alert).getByRole("button", { name: /Try again/ }));
    await waitFor(() => expect(screen.getByText(/seed 999 ·/)).toBeInTheDocument());
  });

  it("offers to unload the language model, and renders that way only after a yes", async () => {
    const detail =
      "Not enough free memory to render beside the loaded language model: 26.1 GB free above " +
      "the 6 GB floor, and this track needs about 33 GB. The language model was not touched.";
    let calls = 0;
    const fetchMock = stubFetch({
      generate: () => {
        calls += 1;
        return calls === 1
          ? jsonResponse({ detail }, 503)
          : jsonResponse(track({ id: "ok", seed: 4242 }));
      },
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Tension" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    const alert = await screen.findByRole("alert");
    const offer = () =>
      within(alert).getByRole("button", { name: "Unload the language model and render" });
    fireEvent.click(offer());
    const ask = within(alert).getByRole("group", { name: "Unload the language model?" });
    expect(ask).toHaveTextContent(
      /reloads on its own when the render finishes, fails or is stopped/,
    );
    fireEvent.click(within(ask).getByRole("button", { name: "Cancel" }));
    expect(jobBodies(fetchMock)).toHaveLength(1);
    fireEvent.click(offer());
    fireEvent.click(screen.getByRole("button", { name: "Unload and render" }));
    await waitFor(() => expect(screen.getByText(/seed 4242 ·/)).toBeInTheDocument());
    expect(jobBodies(fetchMock).map((b) => b.freeLlm === true)).toEqual([false, true]);
  });

  it("try again after a no-room refusal does not unload the language model", async () => {
    let calls = 0;
    const fetchMock = stubFetch({
      generate: () => {
        calls += 1;
        return calls === 1 ? jsonResponse({ detail: "no room" }, 503) : jsonResponse(track({}));
      },
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Tension" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));
    const alert = await screen.findByRole("alert");
    fireEvent.click(within(alert).getByRole("button", { name: /Try again/ }));
    await waitFor(() => expect(calls).toBe(2));
    expect(jobBodies(fetchMock).at(-1)?.freeLlm).toBe(false);
  });

  it("a delete on the kept shelf stays deleted when the older list lands", async () => {
    const keep = track({ id: "keep", prompt: "starport bustle, warm keys" });
    const doomed = track({ id: "doomed", prompt: "combat, driving percussion" });
    setLastValueOwner("owner-1");
    writeLastValue("music.library", [keep, doomed]);
    stubFetch({ library: [keep, doomed] });
    let first: (l: GeneratedMusicOut[]) => void = () => {};
    const list = vi
      .spyOn(api, "listGeneratedMusic")
      .mockImplementationOnce(
        () =>
          new Promise((r) => {
            first = r;
          }),
      )
      .mockResolvedValue([keep]);
    try {
      render(<MusicScreen onClose={noop} onOpenModels={noop} />);
      fireEvent.click(await libraryRow("Open Combat · driving percussion"));
      fireEvent.click(screen.getByRole("button", { name: "Delete track" }));
      fireEvent.click(
        await screen.findByRole("button", { name: "Tap again to delete this track" }),
      );
      await waitFor(() =>
        expect(screen.getByRole("tab", { name: /^Songs\s*1$/ })).toBeInTheDocument(),
      );

      // The read asked for before the delete answers with the track still in it.
      await act(async () => first([keep, doomed]));

      await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
      await waitFor(() =>
        expect(readLastValue<{ id: string }[]>("music.library")?.value.map((t) => t.id)).toEqual([
          "keep",
        ]),
      );
      expect(screen.getByRole("tab", { name: /^Songs\s*1$/ })).toBeInTheDocument();
    } finally {
      clearLastValues();
      setLastValueOwner(null);
    }
  });

  it("a failed read keeps the kept shelf and says it didn't refresh", async () => {
    setLastValueOwner("owner-1");
    writeLastValue("music.library", [track({ id: "kept", title: "Kept Song" })]);
    stubFetch({});
    vi.spyOn(api, "listGeneratedMusic").mockRejectedValue(new ApiError(500, "down"));
    try {
      render(<MusicScreen onClose={noop} onOpenModels={noop} />);
      fireEvent.click(screen.getByRole("tab", { name: /^Songs/ }));

      expect(await screen.findByText(/didn't refresh; this is the last list/)).toBeInTheDocument();
      expect(screen.getByText("Kept Song")).toBeInTheDocument();
    } finally {
      clearLastValues();
      setLastValueOwner(null);
    }
  });

  it("a delete of a track the box no longer has drops the row", async () => {
    const m = stubFetch({ library: [track({ id: "gone", prompt: "combat, driving percussion" })] });
    const del = vi.spyOn(api, "deleteGeneratedMusic").mockRejectedValue(new ApiError(404, "gone"));
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await libraryRow("Open Combat · driving percussion"));
    fireEvent.click(screen.getByRole("button", { name: "Delete track" }));
    fireEvent.click(await screen.findByRole("button", { name: "Tap again to delete this track" }));

    await waitFor(() =>
      expect(screen.getByRole("tab", { name: /^Songs\s*0?$/ })).toBeInTheDocument(),
    );
    expect(del).toHaveBeenCalledWith("gone");
    expect(m).toHaveBeenCalled();
  });

  it("delete is a tap-again confirm that drops the row", async () => {
    const m = stubFetch({
      library: [
        track({ id: "keep", prompt: "starport bustle, warm keys" }),
        track({ id: "doomed", prompt: "combat, driving percussion" }),
      ],
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await libraryRow("Open Combat · driving percussion"));
    fireEvent.click(screen.getByRole("button", { name: "Delete track" }));
    fireEvent.click(await screen.findByRole("button", { name: "Tap again to delete this track" }));
    // A deleted song's page closes back to the list.
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Open Combat · driving percussion" }),
      ).not.toBeInTheDocument(),
    );
    expect(
      screen.getByRole("button", { name: "Open Starport bustle · warm keys" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /^Songs\s*1$/ })).toBeInTheDocument();
    expect(
      m.mock.calls.some(
        ([input, init]) =>
          String(input).endsWith("/api/music/generated/doomed") && init?.method === "DELETE",
      ),
    ).toBe(true);
  });

  it("a star from the track's page shows in the library too", async () => {
    stubFetch({ library: [track({ id: "s1", prompt: "starport bustle, warm keys" })] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await libraryRow("Open Starport bustle · warm keys"));
    fireEvent.click(screen.getByRole("button", { name: "Star" }));
    expect(await screen.findByRole("button", { name: "Unstar" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(screen.getByRole("tab", { name: /^Songs/ }));
    expect(await screen.findByRole("img", { name: "starred" })).toBeInTheDocument();
  });

  it("a cover is painted on demand, previewed, and kept only on Keep", async () => {
    const urls = URL as unknown as Record<string, unknown>;
    urls.createObjectURL = vi.fn(() => "blob:cover");
    urls.revokeObjectURL = vi.fn();
    const m = stubFetch({ library: [track({ id: "c1", prompt: "starport bustle, warm keys" })] });
    // A preview made in this realm: the transport's own Blob isn't one FormData takes here.
    vi.spyOn(api, "paintMusicCover").mockResolvedValue(new Blob(["PNG"], { type: "image/png" }));
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await libraryRow("Open Starport bustle · warm keys"));
    // Nothing is drawn until asked.
    expect(m.mock.calls.some(([input]) => String(input).includes("/cover"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Add cover" }));
    const sheet = screen.getByRole("dialog");
    fireEvent.click(within(sheet).getByRole("button", { name: "Paint a cover" }));
    expect(await within(sheet).findByRole("img", { name: /not kept yet/ })).toBeInTheDocument();
    expect(m.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(false);
    fireEvent.click(within(sheet).getByRole("button", { name: "Keep this cover" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(m.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(true);
    // The kept cover heads Playback, and a tap on it opens the same sheet to Repaint or Edit.
    const art = await screen.findByRole("img", { name: /Cover art for Starport bustle/ });
    expect(art).toHaveAttribute("src", "blob:cover");
    fireEvent.click(screen.getByRole("button", { name: /Open the cover of/ }));
    expect(screen.getByRole("button", { name: "Repaint" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Change something" })).toBeInTheDocument();
    Reflect.deleteProperty(urls, "createObjectURL");
    Reflect.deleteProperty(urls, "revokeObjectURL");
  });

  it("a cover refused while something renders says so", async () => {
    stubFetch({
      library: [track({ id: "c2", prompt: "derelict hull, creaks" })],
      cover: () =>
        jsonResponse(
          { detail: "The box is rendering something else; try the cover once that's done." },
          409,
        ),
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await libraryRow("Open Derelict hull · creaks"));
    fireEvent.click(screen.getByRole("button", { name: "Add cover" }));
    fireEvent.click(screen.getByRole("button", { name: "Paint a cover" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/rendering something else/);
    expect(screen.getByRole("button", { name: "Paint a cover" })).not.toBeDisabled();
  });

  it("the title renames in place, and Suggest a name asks the model", async () => {
    const m = stubFetch({ library: [track({ id: "n1", prompt: "derelict hull, creaks" })] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await libraryRow("Open Derelict hull · creaks"));
    fireEvent.click(screen.getByRole("button", { name: "Rename Derelict hull · creaks" }));
    fireEvent.click(screen.getByRole("button", { name: "Suggest a name" }));
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: "Track name" })).toHaveValue("Moonlit Hull"),
    );
    fireEvent.change(screen.getByRole("textbox", { name: "Track name" }), {
      target: { value: "Hull Breach" },
    });
    // A suggestion is only filled in: nothing is filed until Save.
    const asked = m.mock.calls.find(([input]) => String(input).endsWith("/n1/title"));
    expect(JSON.parse(String(asked?.[1]?.body))).toEqual({ onlyIfUnnamed: false, keep: false });
    expect(m.mock.calls.some(([, init]) => init?.method === "PATCH")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("button", { name: "Rename Hull Breach" })).toBeInTheDocument();
    const patch = m.mock.calls.find(([, init]) => init?.method === "PATCH");
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ title: "Hull Breach" });
  });

  it("the header's GPU chart opens Box vitals", () => {
    stubFetch({});
    const open = vi.fn();
    render(<MusicScreen onClose={noop} onOpenModels={noop} onOpenVitals={open} />);
    expect(screen.queryByRole("button", { name: /Open the library/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /vitals/i }));
    expect(open).toHaveBeenCalled();
  });

  it("Reuse loads a track's settings back into the form", async () => {
    stubFetch({ library: [track({ id: "t5" })] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await libraryRow());
    fireEvent.click(screen.getByRole("button", { name: "Reuse" }));

    expect(promptField().value).toBe("derelict hull, metallic creaks, sparse piano");
    expect((screen.getByLabelText("tempo") as HTMLInputElement).value).toBe("60");
    expect((screen.getByLabelText("key") as HTMLSelectElement).value).toBe("A minor");
    expect((screen.getByLabelText("seed") as HTMLInputElement).value).toBe("88120417");
    expect(screen.getByRole("button", { name: "3/4" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Custom" })).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByText("standard · 3 min · 60 BPM · A minor · 3/4 · seed 88120417"),
    ).toBeInTheDocument();
  });

  it("shows the empty library as one sentence with the action inline", async () => {
    stubFetch({ library: [] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("tab", { name: /^Songs/ }));
    expect(
      await screen.findByText(/No tracks yet — your first render lands here\./),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Write a prompt" }));
    expect(screen.getByRole("tab", { name: "Create" })).toHaveAttribute("aria-selected", "true");
  });

  it("plays a track from an object URL and revokes it on unmount", async () => {
    stubFetch({ library: [track({ id: "t5" })] });
    const create = vi.fn(() => "blob:mock-t5");
    const revoke = vi.fn();
    // jsdom has no object URLs; lend it a pair for this test only.
    const urlApi = URL as unknown as Record<string, unknown>;
    urlApi.createObjectURL = create;
    urlApi.revokeObjectURL = revoke;
    const play = vi
      .spyOn(HTMLMediaElement.prototype, "play")
      .mockImplementation(() => Promise.resolve());
    const { unmount, container } = render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await libraryRow();
    fireEvent.click(screen.getByRole("button", { name: /^Play Derelict hull/ }));
    await waitFor(() => expect(play).toHaveBeenCalled());
    // The Songs tab says something is playing, whatever tab is open.
    fireEvent.play(container.querySelector("audio") as HTMLAudioElement);
    await waitFor(() =>
      expect(
        within(screen.getByRole("tab", { name: /Songs/ })).getByRole("img", { name: "playing" }),
      ).toBeInTheDocument(),
    );
    expect(create).toHaveBeenCalledTimes(1);
    expect(container.querySelector("audio")?.getAttribute("src")).toBe("blob:mock-t5");
    unmount();
    expect(revoke).toHaveBeenCalledWith("blob:mock-t5");
    play.mockRestore();
    Reflect.deleteProperty(urlApi, "createObjectURL");
    Reflect.deleteProperty(urlApi, "revokeObjectURL");
  });

  it("offers a seamless loop only Download, since it is cut audio, not a render", async () => {
    stubFetch({ library: [track({ id: "l1", loopBars: 8, mediaType: "audio/flac" })] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await libraryRow());
    expect(await screen.findByRole("button", { name: /Download/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /New seed/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Reuse/ })).toBeNull();
  });

  it("A model switched off in Settings isn't offered, and the form leaves it", async () => {
    stubFetch({ yue2: "ready", off: ["ace-step-1.5-turbo", "yue2-3b"] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "XL" })).toHaveAttribute("aria-pressed", "true"),
    );
    expect(screen.queryByRole("button", { name: "Standard" })).toBeNull();
    expect(screen.queryByRole("button", { name: "YuE2" })).toBeNull();
  });

  it("Lyrics move the untouched default to YuE2, and a YuE2 instrumental is warned", async () => {
    stubFetch({ yue2: "ready" });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await screen.findByRole("button", { name: "YuE2" });
    fireEvent.click(screen.getByRole("button", { name: "Lyrics" }));
    expect(screen.getByRole("button", { name: "YuE2" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText(/YuE2 sings even with no lyrics/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Instrumental" }));
    expect(screen.getByRole("button", { name: "YuE2" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText(/YuE2 sings even with no lyrics/)).toBeInTheDocument();
  });

  it("Lyrics keep ACE-Step when YuE2 is switched off", async () => {
    stubFetch({ yue2: "ready", off: ["yue2-3b"] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await screen.findByRole("button", { name: "XL" });
    fireEvent.click(screen.getByRole("button", { name: "Lyrics" }));
    expect(screen.getByRole("button", { name: "Standard" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("Lyrics keep a 3/4 song on ACE-Step, since YuE2's score sets its own metre", async () => {
    stubFetch({ yue2: "ready" });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await screen.findByRole("button", { name: "YuE2" });
    fireEvent.click(screen.getByRole("button", { name: "Derelict" }));
    expect(screen.getByRole("button", { name: "3/4" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Lyrics" }));
    expect(screen.getByRole("button", { name: "Standard" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });
});
