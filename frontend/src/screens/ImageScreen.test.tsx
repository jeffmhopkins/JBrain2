import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GeneratedImageOut } from "../api/client";
import { engineState, switchStatus } from "../components/engineFixtures";
import { resetEngineStore, setEngineState } from "../engineState";
import { ImageScreen } from "./ImageScreen";

function img(over: Partial<GeneratedImageOut>): GeneratedImageOut {
  return {
    id: "g1",
    kind: "generate",
    prompt: "a teapot",
    width: 1024,
    height: 1024,
    model: "flux2-klein-4b",
    seed: 418207733,
    created_at: new Date().toISOString(),
    ...over,
  };
}

const noop = () => {};

// Drive the screen against a stubbed transport so the gallery list and the
// generate/edit renders are deterministic. The render returns a fixed row so the
// new tile + its meta are assertable.
function stubFetch(initial: GeneratedImageOut[], rendered?: GeneratedImageOut) {
  const m = vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input instanceof Request ? input.url : input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (path.endsWith("/api/images/generated") && method === "GET") {
      return new Response(JSON.stringify(initial), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (path.endsWith("/api/images/generate") || path.endsWith("/api/images/edit")) {
      const out = rendered ?? img({ id: "new-render", seed: 555111222 });
      return new Response(JSON.stringify(out), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (path.endsWith("/api/images/assist") && method === "POST") {
      const body = JSON.parse(String(init?.body)) as {
        mode: string;
        text: string;
        change?: string;
      };
      const text =
        body.mode === "edit" ? `${body.text}, ${body.change}` : `${body.mode}: ${body.text}`;
      return new Response(JSON.stringify({ text }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (/\/api\/images\/generated\/[^/]+$/.test(path) && method === "DELETE") {
      return new Response(null, { status: 204 });
    }
    throw new Error(`Unexpected fetch: ${method} ${path}`);
  });
  vi.stubGlobal("fetch", m);
  return m;
}

describe("ImageScreen", () => {
  beforeEach(() => {
    // Reduced motion → the render skips the phase timers and reveals as soon as
    // the awaited request resolves, keeping the tests deterministic.
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("switches segments, swapping the Generate and Edit panels", async () => {
    stubFetch([img({})]);
    render(<ImageScreen onClose={noop} />);
    // Generate is the default panel: its prompt label is present.
    expect(screen.getByLabelText("prompt")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Edit" }));
    // The edit panel leads with the source dropzone + the edit-instruction field.
    expect(screen.getByLabelText("edit instruction")).toBeInTheDocument();
    expect(screen.getByText("upload an image, or pick from the gallery")).toBeInTheDocument();
  });

  it("the writing help expands the prompt for its frame and changes it by direction", async () => {
    const m = stubFetch([]);
    render(<ImageScreen onClose={noop} />);
    const prompt = screen.getByLabelText("prompt") as HTMLTextAreaElement;
    // Expand and Change need words to work on.
    expect(screen.getByRole("button", { name: "Expand my prompt" })).toBeDisabled();
    fireEvent.change(prompt, { target: { value: "a fox" } });
    fireEvent.click(screen.getByRole("button", { name: "16:9" }));
    fireEvent.click(screen.getByRole("button", { name: "Expand my prompt" }));
    await waitFor(() => expect(prompt.value).toBe("expand: a fox"));

    fireEvent.click(screen.getByRole("button", { name: "Change my prompt" }));
    fireEvent.change(screen.getByLabelText("What to change in the prompt"), {
      target: { value: "at night" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Change the prompt" }));
    await waitFor(() => expect(prompt.value).toBe("expand: a fox, at night"));
    const sent = m.mock.calls
      .filter(([u]) => String(u).endsWith("/api/images/assist"))
      .map(([, i]) => JSON.parse(String(i?.body)));
    expect(sent[0]).toMatchObject({ field: "prompt", mode: "expand", aspect: "wide" });
    expect(sent[1]).toMatchObject({ mode: "edit", text: "expand: a fox", change: "at night" });

    fireEvent.click(screen.getByRole("button", { name: "Undo the prompt draft" }));
    expect(prompt.value).toBe("expand: a fox");
  });

  it("the edit tab's help drafts an instruction that knows its references", async () => {
    const m = stubFetch([]);
    // The reference slot previews its file by object URL, which jsdom lacks.
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:ref"), revokeObjectURL: vi.fn() });
    const { container } = render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("tab", { name: "Edit" }));
    const refInput = container.querySelector(".imgrefslot input[type=file]") as HTMLInputElement;
    fireEvent.change(refInput, {
      target: { files: [new File(["x"], "ref.png", { type: "image/png" })] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Random edit instruction" }));
    const instruction = screen.getByLabelText("edit instruction") as HTMLTextAreaElement;
    await waitFor(() => expect(instruction.value).toBe("random: "));
    const post = m.mock.calls.find(([u]) => String(u).endsWith("/api/images/assist"));
    expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({
      field: "instruction",
      mode: "random",
      references: 1,
    });
  });

  it("offers only aspect, resolution and seed — no speed, steps or negative prompt", async () => {
    stubFetch([img({})]);
    render(<ImageScreen onClose={noop} />);
    // One model at a fixed step count: the old per-model knobs are gone.
    expect(screen.queryByRole("slider", { name: "steps" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "fast" })).not.toBeInTheDocument();
    expect(screen.queryByText("negative prompt")).not.toBeInTheDocument();
    // The summary previews the backend's preset dims (long edge = the resolution's edge).
    expect(screen.getByText(/1024×1024/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "large" }));
    fireEvent.click(screen.getByRole("button", { name: "16:9" }));
    expect(screen.getByText(/1280×704/)).toBeInTheDocument();
  });

  it("a generate adds a tile to the gallery and shows the result meta", async () => {
    stubFetch([img({ id: "seed-1" })], img({ id: "new-render", seed: 555111222 }));
    render(<ImageScreen onClose={noop} />);
    // The Gallery tab counts the one seeded render.
    await waitFor(() => expect(screen.getByRole("tab", { name: "Gallery 1" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    // The result meta surfaces dimensions · model · seed once revealed.
    await waitFor(() => expect(screen.getByText(/seed 555111222/)).toBeInTheDocument());
    // The new render bumps the live count to 2.
    expect(screen.getByRole("tab", { name: "Gallery 2" })).toBeInTheDocument();
  });

  it("use as edit source populates the edit panel from a result", async () => {
    stubFetch([img({ id: "seed-1" })], img({ id: "new-render", seed: 555111222 }));
    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => screen.getByText("use as edit source"));
    fireEvent.click(screen.getByText("use as edit source"));
    // It flips to Edit with the render set as the source (no longer the dropzone).
    expect(screen.getByLabelText("edit instruction")).toBeInTheDocument();
    expect(screen.getByText("from gallery")).toBeInTheDocument();
    expect(screen.queryByText("upload an image, or pick from the gallery")).not.toBeInTheDocument();
  });

  it("shows the empty-gallery state when there are no renders", async () => {
    stubFetch([]);
    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("tab", { name: "Gallery" }));
    expect(
      screen.getByText(/nothing rendered yet — generate an image and it lands here\./),
    ).toBeInTheDocument();
  });

  it("arms then deletes a render from the lightbox, dropping the tile and count", async () => {
    stubFetch([
      img({ id: "keep", model: "flux2-klein-4b", seed: 111, width: 1024, height: 1024 }),
      img({ id: "doomed", model: "flux2-klein-4b", seed: 12009654, width: 768, height: 1344 }),
    ]);
    render(<ImageScreen onClose={noop} />);
    await waitFor(() => expect(screen.getByRole("tab", { name: "Gallery 2" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("tab", { name: "Gallery 2" }));
    // Open the doomed tile's lightbox (the 768×1344 render uniquely identifies it).
    fireEvent.click(screen.getByRole("button", { name: /generate render 768×1344/ }));
    await waitFor(() => expect(screen.getByText(/seed 12009654/)).toBeInTheDocument());

    // First tap arms (destructive confirm); the second confirms the delete.
    const del = screen.getByRole("button", { name: "delete" });
    fireEvent.click(del);
    const armed = await screen.findByRole("button", { name: /tap again — deletes this render/ });
    fireEvent.click(armed);

    // The lightbox closes and the live count drops to the one surviving render.
    await waitFor(() => expect(screen.getByRole("tab", { name: "Gallery 1" })).toBeInTheDocument());
  });

  it("surfaces the backend error on a failed render, then retries", async () => {
    // First generate fails with an actionable 400 (uninstalled tier); the retry
    // succeeds. Without the catch the spinner would hang forever.
    let calls = 0;
    const m = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input instanceof Request ? input.url : input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (path.endsWith("/api/images/generated") && method === "GET") {
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (path.endsWith("/api/images/generate")) {
        calls += 1;
        if (calls === 1) {
          return new Response(
            JSON.stringify({
              detail:
                "The FLUX.2 [klein] image model isn't installed on this box yet. Run Ops → Update.",
            }),
            { status: 400, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify(img({ id: "ok", seed: 999 })), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      throw new Error(`Unexpected fetch: ${method} ${path}`);
    });
    vi.stubGlobal("fetch", m);

    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    // The actionable detail is shown (not a stuck spinner) with a retry.
    await waitFor(() =>
      expect(screen.getByText(/klein\] image model isn't installed/)).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: "try again" }));
    // The retry resolves and the result meta appears.
    await waitFor(() => expect(screen.getByText(/seed 999/)).toBeInTheDocument());
  });

  it("opens a gallery tile in the lightbox with its meta", async () => {
    stubFetch([img({ id: "seed-1", model: "flux2-klein-4b", seed: 12009654 })]);
    render(<ImageScreen onClose={noop} />);
    await waitFor(() => expect(screen.getByRole("tab", { name: "Gallery 1" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("tab", { name: "Gallery 1" }));
    fireEvent.click(screen.getByRole("button", { name: /generate render 1024×1024/ }));
    // The lightbox shows the kind badge + meta and the use-as-source action.
    await waitFor(() => expect(screen.getByText(/seed 12009654/)).toBeInTheDocument());
  });

  it("gallery tiles load the small thumbnail, lazily, with their place reserved", async () => {
    stubFetch([img({ id: "t1", width: 1024, height: 576 })]);
    render(<ImageScreen onClose={noop} />);
    await waitFor(() => expect(screen.getByRole("tab", { name: "Gallery 1" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("tab", { name: "Gallery 1" }));
    const tile = screen.getByRole("img", { name: "a teapot" });
    expect(tile).toHaveAttribute("src", "/api/images/generated/t1/thumb");
    expect(tile).toHaveAttribute("loading", "lazy");
    expect(tile).toHaveAttribute("width", "1024");
    expect(tile).toHaveAttribute("height", "576");
  });

  it("a very tall capture reserves only the top it shows", async () => {
    stubFetch([img({ id: "tall", width: 1000, height: 8000 })]);
    render(<ImageScreen onClose={noop} />);
    await waitFor(() => expect(screen.getByRole("tab", { name: "Gallery 1" })).toBeInTheDocument());
    fireEvent.click(screen.getByRole("tab", { name: "Gallery 1" }));
    const tile = screen.getByRole("img", { name: "a teapot" });
    expect(tile).toHaveAttribute("width", "1000");
    expect(tile).toHaveAttribute("height", "3000");
  });

  it("a tile retries on its own, then offers tap to retry instead of opening", async () => {
    stubFetch([img({ id: "t1" })]);
    render(<ImageScreen onClose={noop} />);
    await waitFor(() => expect(screen.getByRole("tab", { name: "Gallery 1" })).toBeInTheDocument());
    vi.useFakeTimers();
    try {
      fireEvent.click(screen.getByRole("tab", { name: "Gallery 1" }));
      // Each failure hides the picture (no alt text spilling over the tile) until the retry.
      for (const [n, wait] of [
        [1, 1500],
        [2, 4000],
        [3, 10000],
      ] as const) {
        fireEvent.error(screen.getByRole("img", { name: "a teapot" }));
        expect(screen.queryByRole("img", { name: "a teapot" })).toBeNull();
        expect(screen.queryByText(/tap to retry/)).toBeNull();
        act(() => vi.advanceTimersByTime(wait));
        expect(screen.getByRole("img", { name: "a teapot" })).toHaveAttribute(
          "src",
          `/api/images/generated/t1/thumb?retry=${n}`,
        );
      }
      fireEvent.error(screen.getByRole("img", { name: "a teapot" }));
      expect(screen.getByText("Picture didn't load · tap to retry")).toBeInTheDocument();

      // A tap on a failed tile tries again rather than opening the lightbox.
      fireEvent.click(screen.getByRole("button", { name: /didn't load, tap to retry/ }));
      expect(screen.getByRole("img", { name: "a teapot" })).toHaveAttribute(
        "src",
        "/api/images/generated/t1/thumb?retry=4",
      );
      expect(screen.queryByText(/seed 418207733/)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("ImageScreen engine banner", () => {
  afterEach(() => {
    resetEngineStore();
    vi.unstubAllGlobals();
  });

  it("shows the rose rollback strip under its own header", () => {
    resetEngineStore();
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    stubFetch([]);
    const { container } = render(<ImageScreen onClose={noop} />);
    act(() =>
      setEngineState(engineState({ switch: switchStatus({ id: "rb", stage: "rolled_back" }) })),
    );
    expect(screen.getByText("Switch to Pooled failed")).toBeInTheDocument();
    const nav = container.querySelector(".imgscreen-nav");
    expect(nav?.nextElementSibling?.classList.contains("engine-banners")).toBe(true);
  });
});

describe("ImageScreen HD and the language-model unload", () => {
  beforeEach(() => vi.stubGlobal("matchMedia", () => ({ matches: true })));
  afterEach(() => vi.unstubAllGlobals());
  // The render route answers from `replies` in turn; every body it got is kept.
  function stubRender(replies: Response[], hdEnabled = true) {
    const bodies: Array<Record<string, unknown>> = [];
    const m = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input instanceof Request ? input.url : input);
      if (path.endsWith("/api/images/generated")) {
        return new Response("[]", {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (path.endsWith("/api/settings/image")) {
        const models = [
          { id: "flux2-klein-9b", enabled: hdEnabled, size_gb: 14.9 },
          { id: "flux2-klein-9b-nsfw", enabled: hdEnabled, size_gb: 15.1 },
          { id: "flux2-klein-9b-nsfw-edit", enabled: hdEnabled, size_gb: 15.1 },
        ];
        return new Response(JSON.stringify({ enabled: true, reachable: true, models }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (path.endsWith("/api/images/generate")) {
        bodies.push(JSON.parse(String(init?.body)));
        return replies.shift() ?? new Response("{}", { status: 500 });
      }
      if (path.endsWith("/api/images/edit")) {
        const form = init?.body as FormData;
        bodies.push({
          ...JSON.parse(String(form.get("spec"))),
          references: form.getAll("references").length,
        });
        return replies.shift() ?? new Response("{}", { status: 500 });
      }
      throw new Error(`Unexpected fetch: ${path}`);
    });
    vi.stubGlobal("fetch", m);
    return bodies;
  }
  const ok = () =>
    new Response(JSON.stringify(img({ id: "hd-1", model: "flux2-klein-9b" })), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  const noRoom = () =>
    new Response(JSON.stringify({ detail: "Not enough free memory: 20.0 GB free" }), {
      status: 503,
      headers: { "Content-Type": "application/json" },
    });

  it("HD sends the 9B and standard sends no model", async () => {
    const bodies = stubRender([ok(), ok()]);
    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]?.model).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "HD" }));
    expect(screen.getByText(/HD · 1024×1024/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]?.model).toBe("flux2-klein-9b");
    expect(bodies[1]?.freeLlm).toBe(false);
  });

  it("HD is disabled while its weights aren't on the box", async () => {
    stubRender([], false);
    render(<ImageScreen onClose={noop} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "HD" })).toBeDisabled());
    expect(screen.getByText(/HD isn't downloaded yet/)).toBeInTheDocument();
  });

  it("a no-room refusal offers the unload, and only a yes sends it", async () => {
    const bodies = stubRender([noRoom(), noRoom(), ok()]);
    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => screen.getByText(/20.0 GB free/));
    // Try again is a plain retry: the yes is never assumed.
    fireEvent.click(screen.getByRole("button", { name: "try again" }));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]?.freeLlm).toBe(false);
    await waitFor(() => screen.getByText(/20.0 GB free/));
    fireEvent.click(screen.getByRole("button", { name: "unload the language model and render" }));
    expect(screen.getByText("Unload the language model?")).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "unload and render" }));
    });
    await waitFor(() => expect(bodies).toHaveLength(3));
    expect(bodies[2]?.freeLlm).toBe(true);
    await waitFor(() => expect(screen.getByText(/flux2-klein-9b/)).toBeInTheDocument());
  });

  it("the unload resends the render that was refused, not the form as it is now", async () => {
    const bodies = stubRender([noRoom(), ok()]);
    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "HD" }));
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => screen.getByText(/20.0 GB free/));
    fireEvent.click(screen.getByRole("button", { name: "Standard" }));
    fireEvent.click(screen.getByRole("button", { name: "unload the language model and render" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "unload and render" }));
    });
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toMatchObject({ model: "flux2-klein-9b", freeLlm: true });
  });

  it("NSFW shows only with HD and sends the LoRA model", async () => {
    const bodies = stubRender([ok(), ok()]);
    render(<ImageScreen onClose={noop} />);
    expect(screen.queryByRole("button", { name: "NSFW on" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "HD" }));
    fireEvent.click(screen.getByRole("button", { name: "NSFW on" }));
    expect(screen.getByText(/HD · NSFW · 1024×1024/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]?.model).toBe("flux2-klein-9b-nsfw");
    // Back to Standard drops the LoRA with the 9B, even with the switch left on.
    fireEvent.click(screen.getByRole("button", { name: "Standard" }));
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]?.model).toBeNull();
  });

  const json = (body: GeneratedImageOut) =>
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });

  it("an NSFW render edits through the NSFW edit, with no references", async () => {
    const nsfw = img({ id: "n-1", model: "flux2-klein-9b-nsfw" });
    const bodies = stubRender([json(nsfw), json(img({ id: "e-1", kind: "edit" }))]);
    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "HD" }));
    fireEvent.click(screen.getByRole("button", { name: "NSFW on" }));
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => screen.getByRole("button", { name: "use as edit source" }));
    fireEvent.click(screen.getByRole("button", { name: "use as edit source" }));
    // Only the NSFW edit takes an NSFW render, so it came on with the pick.
    expect(screen.getByText(/HD · NSFW · medium/)).toBeInTheDocument();
    expect(screen.queryByText(/up to 2, for style/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Apply edit" }));
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toMatchObject({
      model: "flux2-klein-9b-nsfw-edit",
      sourceImageId: "n-1",
      references: 0,
    });
    // Switched off with the NSFW render still the source, the plain edit would be refused.
    fireEvent.click(screen.getByRole("button", { name: "NSFW off" }));
    expect(screen.getByRole("button", { name: "Apply edit" })).toBeDisabled();
    expect(screen.getByText(/edited with HD and NSFW on/)).toBeInTheDocument();
  });

  it("an NSFW edit refuses an uploaded source and won't take one", async () => {
    stubRender([]);
    const { container } = render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("tab", { name: "Edit" }));
    const input = container.querySelector<HTMLInputElement>('.imgdrop input[type="file"]');
    expect(input).not.toBeNull();
    fireEvent.change(input as HTMLInputElement, {
      target: { files: [new File(["x"], "photo.png", { type: "image/png" })] },
    });
    fireEvent.click(screen.getByRole("button", { name: "HD" }));
    fireEvent.click(screen.getByRole("button", { name: "NSFW on" }));
    expect(screen.getByRole("button", { name: "Apply edit" })).toBeDisabled();
    expect(screen.getByText(/not an upload or an edit of one/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove source" }));
    expect(screen.getByText("NSFW edits a render the box generated")).toBeInTheDocument();
    expect(container.querySelector<HTMLInputElement>('.imgdrop input[type="file"]')?.disabled).toBe(
      true,
    );
  });

  it("a failure that isn't about room offers no unload", async () => {
    stubRender([new Response(JSON.stringify({ detail: "ComfyUI is down" }), { status: 502 })]);
    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => screen.getByRole("button", { name: "try again" }));
    expect(
      screen.queryByRole("button", { name: "unload the language model and render" }),
    ).not.toBeInTheDocument();
  });
});

describe("ImageScreen tabs", () => {
  beforeEach(() => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("the header's GPU chart opens Box vitals", () => {
    stubFetch([]);
    const open = vi.fn();
    render(<ImageScreen onClose={noop} onOpenVitals={open} />);
    expect(screen.queryByRole("button", { name: /Open gallery/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /vitals/i }));
    expect(open).toHaveBeenCalled();
  });

  it("pick from gallery opens the Gallery tab and a tap sets the edit source", async () => {
    stubFetch([img({ id: "seed-1" })]);
    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("tab", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: /pick from gallery/ }));
    expect(screen.getByRole("tab", { name: /Gallery/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("tap a render to use it as the edit source")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: /generate render/ }));
    expect(screen.getByRole("tab", { name: "Edit" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("from gallery")).toBeInTheDocument();
  });

  it("an NSFW edit's pick greys out a render the box didn't make", async () => {
    stubFetch([
      img({ id: "plain-edit", kind: "edit", width: 768, height: 1344 }),
      img({ id: "gen", kind: "generate" }),
    ]);
    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("tab", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "HD" }));
    fireEvent.click(screen.getByRole("button", { name: "NSFW on" }));
    fireEvent.click(screen.getByRole("button", { name: /pick from gallery/ }));
    expect(await screen.findByRole("button", { name: /edit render 768×1344/ })).toBeDisabled();
    // Tapping the tab it is already on keeps the pick going.
    fireEvent.click(screen.getByRole("tab", { name: /Gallery/ }));
    fireEvent.click(screen.getByRole("button", { name: /generate render/ }));
    expect(screen.getByRole("tab", { name: "Edit" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("from gallery")).toBeInTheDocument();
  });

  it("opening the Gallery tab directly views renders, not picks them", async () => {
    stubFetch([img({ id: "seed-1" })]);
    render(<ImageScreen onClose={noop} />);
    fireEvent.click(screen.getByRole("tab", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: /pick from gallery/ }));
    fireEvent.click(screen.getByRole("tab", { name: "Generate" }));
    fireEvent.click(screen.getByRole("tab", { name: /Gallery/ }));
    expect(screen.getByText(/tap to view/)).toBeInTheDocument();
  });
});
