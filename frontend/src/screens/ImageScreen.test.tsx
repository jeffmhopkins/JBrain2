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
    // The gallery badge starts at the one seeded render.
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /Open gallery \(1 renders\)/ }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    // The result meta surfaces dimensions · model · seed once revealed.
    await waitFor(() => expect(screen.getByText(/seed 555111222/)).toBeInTheDocument());
    // The new render bumps the live count to 2.
    expect(screen.getByRole("button", { name: /Open gallery \(2 renders\)/ })).toBeInTheDocument();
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
    fireEvent.click(screen.getByRole("button", { name: /Open gallery/ }));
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
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /Open gallery \(2 renders\)/ }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: /Open gallery \(2 renders\)/ }));
    // Open the doomed tile's lightbox (the 768×1344 render uniquely identifies it).
    fireEvent.click(screen.getByRole("button", { name: /generate render 768×1344/ }));
    await waitFor(() => expect(screen.getByText(/seed 12009654/)).toBeInTheDocument());

    // First tap arms (destructive confirm); the second confirms the delete.
    const del = screen.getByRole("button", { name: "delete" });
    fireEvent.click(del);
    const armed = await screen.findByRole("button", { name: /tap again — deletes this render/ });
    fireEvent.click(armed);

    // The lightbox closes and the live count drops to the one surviving render.
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /Open gallery \(1 renders\)/ }),
      ).toBeInTheDocument(),
    );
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
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /Open gallery \(1 renders\)/ }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: /Open gallery \(1 renders\)/ }));
    fireEvent.click(screen.getByRole("button", { name: /generate render 1024×1024/ }));
    // The lightbox shows the kind badge + meta and the use-as-source action.
    await waitFor(() => expect(screen.getByText(/seed 12009654/)).toBeInTheDocument());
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
