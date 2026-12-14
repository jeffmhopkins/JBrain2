import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GeneratedMusicOut, ImageSettings } from "../api/client";
import { MusicScreen } from "./MusicScreen";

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
    ...over,
  };
}

function settings(musicEnabled: boolean): ImageSettings {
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
    ],
  };
}

const noop = () => {};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

interface Stub {
  library?: GeneratedMusicOut[];
  installed?: boolean;
  generate?: () => Response;
}

// A stubbed transport so the library, the gate and the render are deterministic. It
// records every call so a test can read back what the form sent.
function stubFetch({ library = [], installed = true, generate }: Stub) {
  const m = vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input instanceof Request ? input.url : input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (path.endsWith("/api/settings/image") && method === "GET") {
      return jsonResponse(settings(installed));
    }
    if (path.endsWith("/api/music/generated") && method === "GET") return jsonResponse(library);
    if (path.endsWith("/api/music/generate") && method === "POST") {
      return generate ? generate() : jsonResponse(track({ id: "new", seed: 555111222 }));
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

function promptField(): HTMLTextAreaElement {
  return screen.getByLabelText("style & mood") as HTMLTextAreaElement;
}

describe("MusicScreen", () => {
  beforeEach(() => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("a mood preset fills the tags, tempo, key and time signature", async () => {
    stubFetch({});
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Combat" }));
    expect(promptField().value).toBe("combat, driving percussion, distorted bass, brass stabs");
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
    const m = stubFetch({
      library: [track({ id: "old" })],
      generate: () =>
        jsonResponse(
          track({
            id: "new",
            prompt: "calm space, ambient",
            durationS: 60,
            bpm: 72,
            keyscale: "D minor",
            timesignature: "4",
            seed: 555111222,
            renderSeconds: 41,
          }),
        ),
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Jump to library (1 tracks)" }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Calm space" }));
    fireEvent.click(screen.getByRole("button", { name: "Render track" }));

    await waitFor(() => expect(screen.getByText(/rendered in 41 s/)).toBeInTheDocument());
    expect(
      screen.getByText(
        "1 min · 72 BPM · D minor · 4/4 · seed 555111222 · ACE-Step 1.5 turbo · rendered in 41 s",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Jump to library (2 tracks)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open Calm space · ambient" })).toBeInTheDocument();

    const post = m.mock.calls.find(([, init]) => init?.method === "POST");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      prompt: "calm space, ambient, slow synth pads, distant drones, wide reverb",
      durationS: 60,
      bpm: 72,
      keyscale: "D minor",
      timesignature: "4",
      seed: null,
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
    });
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

  it("delete is a tap-again confirm that drops the row", async () => {
    const m = stubFetch({
      library: [
        track({ id: "keep", prompt: "starport bustle, warm keys" }),
        track({ id: "doomed", prompt: "combat, driving percussion" }),
      ],
    });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Open Combat · driving percussion" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(await screen.findByRole("button", { name: /tap again — deletes this track/ }));

    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Open Combat · driving percussion" }),
      ).not.toBeInTheDocument(),
    );
    expect(
      screen.getByRole("button", { name: "Open Starport bustle · warm keys" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Jump to library (1 tracks)" })).toBeInTheDocument();
    expect(
      m.mock.calls.some(
        ([input, init]) =>
          String(input).endsWith("/api/music/generated/doomed") && init?.method === "DELETE",
      ),
    ).toBe(true);
  });

  it("Reuse loads a track's settings back into the form", async () => {
    stubFetch({ library: [track({ id: "t5" })] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    fireEvent.click(await screen.findByRole("button", { name: /^Open Derelict hull/ }));
    fireEvent.click(screen.getByRole("button", { name: "Reuse" }));

    expect(promptField().value).toBe("derelict hull, metallic creaks, sparse piano");
    expect((screen.getByLabelText("tempo") as HTMLInputElement).value).toBe("60");
    expect((screen.getByLabelText("key") as HTMLSelectElement).value).toBe("A minor");
    expect((screen.getByLabelText("seed") as HTMLInputElement).value).toBe("88120417");
    expect(screen.getByRole("button", { name: "3/4" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Custom" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("3 min · 60 BPM · A minor · 3/4 · seed 88120417")).toBeInTheDocument();
  });

  it("shows the empty library as one sentence with the action inline", async () => {
    stubFetch({ library: [] });
    render(<MusicScreen onClose={noop} onOpenModels={noop} />);
    expect(
      await screen.findByText(/No tracks yet — your first render lands here\./),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Write a prompt above" })).toBeInTheDocument();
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
    fireEvent.click(await screen.findByRole("button", { name: /^Play Derelict hull/ }));
    await waitFor(() => expect(play).toHaveBeenCalled());
    expect(create).toHaveBeenCalledTimes(1);
    expect(container.querySelector("audio")?.getAttribute("src")).toBe("blob:mock-t5");
    unmount();
    expect(revoke).toHaveBeenCalledWith("blob:mock-t5");
    play.mockRestore();
    Reflect.deleteProperty(urlApi, "createObjectURL");
    Reflect.deleteProperty(urlApi, "revokeObjectURL");
  });
});
