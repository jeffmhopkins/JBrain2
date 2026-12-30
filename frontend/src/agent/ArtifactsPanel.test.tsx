import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { ArtifactsPanel, canKeep, canLabel, fmtLength } from "./ArtifactsPanel";
import { streamingAssistant, userMessage } from "./transcript";
import { loadPeaks } from "./waveform";

// No decoder in jsdom: a tile's waveform comes from the loader, which waveform.test covers.
vi.mock("./waveform", async (orig) => ({
  ...(await orig<typeof import("./waveform")>()),
  loadPeaks: vi.fn(() => Promise.resolve(null)),
}));

const messages = [
  userMessage("look", [
    { id: "a1", filename: "dog.jpg", media_type: "image/jpeg", size_bytes: 10 },
    { id: "a2", filename: "lab.pdf", media_type: "application/pdf", size_bytes: 10 },
    { id: "a3", filename: "memo.m4a", media_type: "audio/mp4", size_bytes: 10 },
  ]),
  {
    ...streamingAssistant(),
    streaming: false,
    views: [
      {
        view: "generated_image",
        surface: "inline" as const,
        data: { image_id: "g1", prompt: "a fox" },
        refs: [],
      },
      {
        view: "deep_research_report",
        surface: "inline" as const,
        data: { question: "Why foxes?", report_md: "Foxes are **clever**." },
        refs: [],
      },
    ],
  },
];

type VideoStatus = Awaited<ReturnType<typeof api.getGeneratedVideo>>;

function renderTurn(data: Record<string, unknown>) {
  return [
    {
      ...streamingAssistant(),
      streaming: false,
      views: [{ view: "generated_video", surface: "inline" as const, data, refs: [] }],
    },
  ];
}

describe("ArtifactsPanel", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("adds a file from + Add: a progress tile, then the owner's file on the shelf", async () => {
    vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
    const pending = vi.spyOn(api, "pendingShelf").mockResolvedValue([]);
    let finish: () => void = () => {};
    const upload = vi.spyOn(api, "shelveChatFile").mockImplementation(
      (_sid, file, onProgress) =>
        new Promise((resolve) => {
          onProgress(1, 4);
          finish = () =>
            resolve({ id: "v9", filename: file.name, media_type: file.type, size_bytes: 4 });
        }),
    );
    render(<ArtifactsPanel messages={[]} sessionId="s1" onClose={vi.fn()} />);
    expect(
      screen.getByText(/Tap \+ to put a file here without sending it to jerv/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add a file to Artifacts" }));
    const input = screen.getByTestId("art-add-input");
    const film = new File(["abcd"], "beach.mp4", { type: "video/mp4" });
    fireEvent.change(input, { target: { files: [film] } });
    expect(upload).toHaveBeenCalledWith("s1", film, expect.any(Function));
    expect(await screen.findByText(/beach\.mp4 · 0\.1 MB of 0\.1 MB/)).toBeInTheDocument();
    pending.mockResolvedValue([
      { id: "v9", filename: "beach.mp4", media_type: "video/mp4", size_bytes: 4, shelved: true },
    ]);
    await act(async () => finish());
    const tile = await screen.findByRole("button", { name: /beach\.mp4/ });
    expect(tile.className).toContain("art-tile-mine");
    expect(tile.className).not.toContain("art-upload");
  });

  it("says a file jerv saved from the web came from there, not from the owner", () => {
    const saved = [
      {
        ...streamingAssistant(),
        streaming: false,
        views: [
          {
            view: "saved_file",
            surface: "inline" as const,
            data: { attachment_id: "w1", filename: "prices.csv", media_type: "text/csv" },
            refs: [],
          },
        ],
      },
    ];
    render(<ArtifactsPanel messages={saved} onClose={vi.fn()} />);
    const tile = screen.getByRole("link", { name: "prices.csv · file · saved from the web" });
    expect(tile.getAttribute("href")).toContain("/chat-attachments/w1");
    expect(tile.className).not.toContain("art-tile-mine");
  });

  it("opens a PDF jerv made in its own viewer, with the first page as its tile", async () => {
    const layout = vi.spyOn(api, "chatAttachmentPdfLayout").mockResolvedValue({
      pages: 2,
      sizes: [
        [612, 792],
        [612, 792],
      ],
    });
    const made = [
      {
        ...streamingAssistant(),
        streaming: false,
        views: [
          {
            view: "pdf_document",
            surface: "inline" as const,
            data: {
              attachment_id: "p1",
              filename: "FOXO3 Gene and Longevity.pdf",
              title: "FOXO3 Gene and Longevity",
              pages: 2,
            },
            refs: [],
          },
        ],
      },
    ];
    render(<ArtifactsPanel messages={made} onClose={vi.fn()} />);
    const tile = screen.getByRole("button", {
      name: "FOXO3 Gene and Longevity · pdf · made in this chat",
    });
    expect(tile.querySelector("img")?.getAttribute("src")).toBe(
      "/api/chat-attachments/p1/small/640",
    );
    await act(async () => fireEvent.click(tile));
    expect(layout).toHaveBeenCalledWith("p1");
    const pages = await screen.findAllByRole("img", { name: /Page \d of 2/ });
    expect(pages.map((p) => p.getAttribute("src"))).toEqual([
      "/api/chat-attachments/p1/pdf/1/1280",
      "/api/chat-attachments/p1/pdf/2/1280",
    ]);
    expect(
      screen.getByRole("link", { name: "Download FOXO3 Gene and Longevity.pdf" }),
    ).toBeTruthy();
  });

  it("folds in what the chat's crew made, marked by who made it", async () => {
    vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
    const heron = {
      view: "generated_image",
      surface: "inline",
      data: { image_id: "g9", prompt: "a heron" },
      refs: [],
    };
    const crew = vi.spyOn(api, "getCrew").mockResolvedValue([
      {
        session_id: "c1",
        title: "Heron page",
        agent: "builder",
        turns: [
          {
            role: "assistant",
            content: "done",
            tools: [{ id: "t1", name: "draw_image", ok: true, sources: [], view: heron }],
          },
          // The chat's own fox, which a member also shows, stays the chat's.
          {
            role: "assistant",
            content: "",
            tools: [
              {
                id: "t2",
                name: "view_images",
                ok: true,
                sources: [],
                view: { ...heron, data: { image_id: "g1", prompt: "a fox" } },
              },
            ],
          },
        ],
      },
    ] as Awaited<ReturnType<typeof api.getCrew>>);
    render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
    expect(
      await screen.findByRole("button", {
        name: /^a heron · .*made by Heron page, of this chat's crew/,
      }),
    ).toBeInTheDocument();
    expect(screen.getByText("by Heron page · draft")).toBeInTheDocument();
    // The Crew chip narrows the shelf to the crew's work.
    fireEvent.click(screen.getByRole("button", { name: "Crew" }));
    expect(screen.queryByRole("button", { name: /^a fox · / })).toBeNull();
    expect(screen.getByRole("button", { name: /^a heron · / })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Crew" }));
    expect(
      screen.getByRole("button", { name: /^a fox · .*made in this chat/ }),
    ).toBeInTheDocument();
    expect(crew).toHaveBeenCalledWith("s1");
  });

  it("shows a widget once, as its newest picture, and opens its card with the refresh", async () => {
    vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
    vi.spyOn(api, "getCrew").mockResolvedValue([]);
    const card = (image: string) => ({
      view: "widget_card",
      surface: "inline" as const,
      data: { widget_id: "w1", session_id: "s1", name: "wheres-the-iss", image_id: image },
      refs: [],
    });
    const runs = [card("img-1"), card("img-2")].map((v) => ({
      ...streamingAssistant(),
      streaming: false,
      views: [v],
    }));
    // The card store holds the widget's newest run, newer than any card in the transcript.
    const live = vi.spyOn(api, "widgetCard").mockResolvedValue({
      id: "w1",
      session_id: "s1",
      name: "wheres-the-iss",
      title: "Where's the ISS",
      approved: true,
      running: false,
      image_id: "img-9",
      as_of: null,
      fetched_at: null,
      ran_at: null,
      ok_at: null,
      error: null,
      controls: [],
      values: {},
      ask: null,
    });
    render(<ArtifactsPanel messages={runs} sessionId="s1" onClose={vi.fn()} />);
    const tile = await screen.findByRole("button", { name: /^Wheres the iss · widget · / });
    await waitFor(() => expect(tile.querySelector("img")?.getAttribute("src")).toContain("img-9"));
    const small = tile.querySelector("img")?.getAttribute("src");
    // A small version the box couldn't make falls back to the full picture, never a broken tile.
    fireEvent.error(tile.querySelector("img") as HTMLImageElement);
    await waitFor(() => {
      const full = tile.querySelector("img")?.getAttribute("src");
      expect(full).toContain("img-9");
      expect(full).not.toBe(small);
    });
    expect(live).toHaveBeenCalledWith("w1");
    expect(screen.getAllByRole("button", { name: /· widget · / })).toHaveLength(1);
    fireEvent.click(tile);
    expect(await screen.findByRole("button", { name: /^Refresh Where's the ISS/ })).toBeTruthy();
  });

  it("calls no crew piece a draft before the labels are read", async () => {
    vi.spyOn(api, "listArtifactLabels").mockReturnValue(new Promise(() => {}));
    const heron = {
      view: "generated_image",
      surface: "inline",
      data: { image_id: "g9", prompt: "a heron" },
      refs: [],
    };
    vi.spyOn(api, "getCrew").mockResolvedValue([
      {
        session_id: "c1",
        title: "Heron page",
        agent: "builder",
        turns: [
          {
            role: "assistant",
            content: "done",
            tools: [{ id: "t1", name: "draw_image", ok: true, sources: [], view: heron }],
          },
        ],
      },
    ] as Awaited<ReturnType<typeof api.getCrew>>);
    render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
    expect(await screen.findByText("by Heron page")).toBeInTheDocument();
    expect(screen.queryByText(/· draft/)).toBeNull();
  });

  it("reads the crew again when jerv's turn settles", async () => {
    vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
    const crew = vi.spyOn(api, "getCrew").mockResolvedValue([]);
    const asked = userMessage("make a page");
    const live = [asked, { ...streamingAssistant(), streaming: true }];
    const { rerender } = render(
      <ArtifactsPanel messages={live} sessionId="s1" onClose={vi.fn()} />,
    );
    await waitFor(() => expect(crew).toHaveBeenCalledTimes(1));
    rerender(
      <ArtifactsPanel
        messages={[asked, { ...streamingAssistant(), streaming: false }]}
        sessionId="s1"
        onClose={vi.fn()}
      />,
    );
    await waitFor(() => expect(crew).toHaveBeenCalledTimes(2));
  });

  it("says what collects here when the chat has nothing yet", () => {
    render(<ArtifactsPanel messages={[]} onClose={vi.fn()} />);
    expect(screen.getByText(/Nothing here yet/)).toBeInTheDocument();
  });

  it("mixes every kind on one shelf in the chat's order, newest first", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    expect(screen.getByText("this chat · 5")).toBeInTheDocument();
    // The assistant turn came after the uploads: its report, then its image (a turn's own
    // views newest first too), then the owner's files, latest attached first.
    const order = [...document.querySelectorAll(".art-tile")].map((t) =>
      t.getAttribute("aria-label"),
    );
    expect(order).toEqual([
      "Why foxes? · report · made in this chat",
      "a fox · made in this chat",
      "memo.m4a · audio · you attached",
      "lab.pdf · pdf · you attached",
      "dog.jpg · you attached",
    ]);
    // What isn't a picture is a square card saying what it is; the owner's own wears
    // person mark clear of its glyph, top-right, and the owner's edge.
    const memo = screen.getByRole("button", { name: "memo.m4a · audio · you attached" });
    expect(memo.querySelector(".art-card-kind")?.textContent).toBe("audio");
    expect(memo.querySelector(".art-tile-mark.art-tile-tag-end svg")).not.toBeNull();
    expect(memo).toHaveClass("art-tile-mine");
    const dog = screen.getByRole("button", { name: "dog.jpg · you attached" });
    const dogTag = dog.querySelector(".art-tile-tag");
    expect(dogTag).toHaveClass("art-tile-mark");
    expect(dogTag).not.toHaveClass("art-tile-tag-end");
    expect(dog).toHaveClass("art-tile-mine");
    const pdf = screen.getByRole("button", { name: "lab.pdf · pdf · you attached" });
    expect(pdf).toHaveClass("art-tile-mine");
    // What jerv made has neither.
    const report = screen.getByRole("button", { name: "Why foxes? · report · made in this chat" });
    expect(report).not.toHaveClass("art-tile-mine");
    expect(report.querySelector(".art-tile-tag")).toBeNull();
    // A PDF opens in the panel's own viewer, so its tile is its first page, not a link.
    expect(pdf.querySelector("img")?.getAttribute("src")).toBe(
      "/api/chat-attachments/a2/small/640",
    );
  });

  it("sizes each tile to its own shape, learning an upload's when it loads", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    const dog = screen.getByRole("button", { name: "dog.jpg · you attached" });
    expect(dog.style.flexGrow).toBe("1");
    const img = dog.querySelector("img") as HTMLImageElement;
    Object.defineProperty(img, "naturalWidth", { value: 1600 });
    Object.defineProperty(img, "naturalHeight", { value: 1200 });
    fireEvent.load(img);
    expect(dog.style.flexGrow).toBe(String(1600 / 1200));
  });

  it("tags a rendered page, and names it in the tile's label", () => {
    render(
      <ArtifactsPanel
        messages={[
          {
            ...streamingAssistant(),
            streaming: false,
            views: [
              {
                view: "generated_image",
                surface: "inline" as const,
                data: {
                  image_id: "p1",
                  prompt: "this is fine",
                  provenance: "html",
                  width: 1800,
                  height: 2378,
                },
                refs: [],
              },
            ],
          },
        ]}
        onClose={vi.fn()}
      />,
    );
    const tile = screen.getByRole("button", { name: "this is fine · page · made in this chat" });
    expect(tile.querySelector(".art-tile-tag")?.textContent).toBe("page");
    // Its own shape, held before the picture loads; never a square crop.
    expect(tile.querySelector("img")?.style.aspectRatio).toBe(String(1800 / 2378));
  });

  it("opens a still full-screen", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    // The tiles show the box's small versions; the viewer opens the full file.
    expect(
      screen.getByRole("button", { name: "a fox · made in this chat" }).querySelector("img"),
    ).toHaveAttribute("src", "/api/images/generated/g1/small/640");
    expect(
      screen.getByRole("button", { name: "dog.jpg · you attached" }).querySelector("img"),
    ).toHaveAttribute("src", expect.stringMatching(/^\/api\/chat-attachments\/.+\/small\/640$/));
    // A small version that fails (a GIF the box leaves whole) falls back to the full file.
    const fox = screen
      .getByRole("button", { name: "a fox · made in this chat" })
      .querySelector("img") as HTMLImageElement;
    fireEvent.error(fox);
    expect(
      screen.getByRole("button", { name: "a fox · made in this chat" }).querySelector("img"),
    ).toHaveAttribute("src", "/api/images/generated/g1");
    fireEvent.click(screen.getByRole("button", { name: "a fox · made in this chat" }));
    expect(document.querySelector(".fb-lightbox")).not.toBeNull();
    expect(document.querySelector(".fb-lightbox-img")).toHaveAttribute(
      "src",
      "/api/images/generated/g1",
    );
  });

  it("pages the full-screen viewer through the shelf's stills in its order", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    // Newest first: jerv's fox, then the dog photo the owner attached.
    fireEvent.click(screen.getByRole("button", { name: "dog.jpg · you attached" }));
    expect(document.querySelector(".fb-lightbox-count")?.textContent).toBe("2 / 2");
    fireEvent.click(screen.getByRole("button", { name: "Previous image" }));
    expect(document.querySelector(".fb-lightbox-img")).toHaveAttribute(
      "src",
      "/api/images/generated/g1",
    );
  });

  it("keeps the open still put when the chat makes a new one", () => {
    const { rerender } = render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "a fox · made in this chat" }));
    const newer = {
      ...streamingAssistant(),
      streaming: false,
      views: [
        {
          view: "generated_image",
          surface: "inline" as const,
          data: { image_id: "g2", prompt: "a hare" },
          refs: [],
        },
      ],
    };
    rerender(<ArtifactsPanel messages={[...messages, newer]} onClose={vi.fn()} />);
    expect(document.querySelector(".fb-lightbox-img")).toHaveAttribute(
      "src",
      "/api/images/generated/g1",
    );
    expect(document.querySelector(".fb-lightbox-count")?.textContent).toBe("1 / 2");
  });

  it("drops the full-screen viewer when the panel closes under it", () => {
    const { rerender } = render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "a fox · made in this chat" }));
    expect(document.querySelector(".fb-lightbox")).not.toBeNull();
    rerender(<ArtifactsPanel messages={messages} onClose={vi.fn()} shown={false} />);
    expect(document.querySelector(".fb-lightbox")).toBeNull();
  });

  it("opens a report on its own card, and goes back to the shelf", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    fireEvent.click(screen.getByText("Why foxes?"));
    expect(screen.getByLabelText("Why foxes?")).toBeInTheDocument();
    // The report's own registry card, not a copy of it.
    expect(document.querySelector(".art-viewer .tool-view")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Back to artifacts" }));
    expect(screen.getByLabelText("Artifacts")).toBeInTheDocument();
  });

  it("opens a plan live, with what its steps made, and goes back to it", async () => {
    const plan = {
      view: "plan_card",
      surface: "inline" as const,
      data: {
        session_id: "s1",
        plan_id: "p1",
        title: "Fox study",
        status: "in_work",
        body: "",
        tasks: [
          { id: "1", title: "Read up", status: "done" as const },
          { id: "2", title: "Write it up", status: "todo" as const },
        ],
        results: [{ task_id: "1", note: "Foxes cache food." }],
      },
      refs: [],
    };
    const getPlan = vi.spyOn(api, "getPlan").mockResolvedValue({
      plan_id: "p1",
      session_id: "s1",
      title: "Fox study",
      tasks: plan.data.tasks,
      body: "",
      status: "in_work",
      updated_at: "2026-12-16T00:00:00Z",
      results: plan.data.results,
      continuation_due_at: null,
      awaiting_owner: false,
      continuations_used: 1,
      max_continuations: 20,
      background: false,
      chain_tokens: 0,
      max_chain_tokens: 3_000_000,
      chain_started_at: null,
      max_chain_seconds: 10_800,
      budget_spent: false,
    });
    const turns = [
      ...messages,
      {
        ...streamingAssistant(),
        streaming: false,
        views: [
          {
            view: "deep_research_report",
            surface: "inline" as const,
            data: { question: "Fox dens", report_md: "Dens." },
            refs: [],
          },
          {
            view: "generated_image",
            surface: "inline" as const,
            data: { image_id: "g2", prompt: "a den map" },
            refs: [],
          },
          plan,
        ],
      },
    ];
    vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
    render(<ArtifactsPanel messages={turns} sessionId="s1" onClose={vi.fn()} />);
    const tile = await screen.findByRole("button", { name: /^Fox study · plan · 1\/2/ });
    // On the shelf, the plan's report says whose it is; the chat's own report doesn't.
    expect(screen.getByRole("button", { name: /^Fox dens .*made for a plan/ })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /^Why foxes\? · report · made in this chat$/ }),
    ).toBeInTheDocument();
    fireEvent.click(tile);
    // The live plan card reads the plan itself.
    await waitFor(() => expect(getPlan).toHaveBeenCalledWith("p1"));
    expect(screen.getByText("Made for this plan · 2")).toBeInTheDocument();
    const work = document.querySelector(".art-plan-work") as HTMLElement;
    expect(within(work).queryByText("Why foxes?")).toBeNull();
    // A picture the plan made opens full-screen and takes its menu from inside the plan,
    // paging through the plan's stills only.
    const still = within(work).getByRole("button", { name: /^a den map · / });
    fireEvent.click(still);
    expect(document.querySelector(".fb-lightbox")).not.toBeNull();
    expect(document.querySelector(".fb-lightbox")?.textContent ?? "").not.toMatch(/\d+ \/ \d+/);
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.contextMenu(still);
    // The plan's own Final, and the picture's in its menu.
    expect(screen.getAllByRole("button", { name: "Final", pressed: false })).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(document.querySelector(".fb-lightbox")).not.toBeNull();
    fireEvent.click(within(work).getByText("Fox dens"));
    fireEvent.click(screen.getByRole("button", { name: "Back to the plan" }));
    expect(screen.getByText("Made for this plan · 2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back to artifacts" }));
    expect(screen.getByLabelText("Artifacts")).toBeInTheDocument();
  });

  it("adds a run's picture to the task that ran it from the long-press menu", async () => {
    vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
    vi.spyOn(api, "pendingShelf").mockResolvedValue([]);
    vi.spyOn(api, "chatTask").mockResolvedValue({ task_id: "t1", name: "Morning TV", count: 2 });
    const add = vi.spyOn(api, "addToTask").mockResolvedValue({
      id: "x1",
      name: "a fox",
      note: "",
      read_at_start: false,
      filename: "fox.png",
      media_type: "image/png",
      size_bytes: 10,
      is_text: false,
      source: { from: "chat" },
      created_at: "2026-12-23T00:00:00Z",
      updated_at: "2026-12-23T00:00:00Z",
    });
    render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
    fireEvent.contextMenu(await screen.findByRole("button", { name: /^a fox · / }));
    fireEvent.click(await screen.findByRole("button", { name: "Add to the task" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("s1", "img:g1"));
    expect(await screen.findByText(/Added to “Morning TV”/)).toBeInTheDocument();
  });

  it("drops the task's action when the panel moves to a chat no task ran", async () => {
    vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
    vi.spyOn(api, "pendingShelf").mockResolvedValue([]);
    vi.spyOn(api, "chatTask").mockImplementation(async (sid) =>
      sid === "s1" ? { task_id: "t1", name: "Morning TV", count: 2 } : null,
    );
    const { rerender } = render(
      <ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />,
    );
    fireEvent.contextMenu(await screen.findByRole("button", { name: /^a fox · / }));
    expect(await screen.findByRole("button", { name: "Add to the task" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    rerender(<ArtifactsPanel messages={messages} sessionId="s2" onClose={vi.fn()} />);
    fireEvent.contextMenu(await screen.findByRole("button", { name: /^a fox · / }));
    expect(await screen.findByRole("button", { name: "Open" })).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Add to the task" })).toBeNull(),
    );
  });

  it("offers Add to the task only in a task's run chat", async () => {
    vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
    vi.spyOn(api, "pendingShelf").mockResolvedValue([]);
    vi.spyOn(api, "chatTask").mockResolvedValue(null);
    render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
    fireEvent.contextMenu(await screen.findByRole("button", { name: /^a fox · / }));
    expect(await screen.findByRole("button", { name: "Open" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add to the task" })).toBeNull();
  });

  it("opens a document in full, with share, download and copy", () => {
    const doc = [
      {
        ...streamingAssistant(),
        streaming: false,
        views: [
          {
            view: "markdown_document",
            surface: "inline" as const,
            data: { title: "Packing list", markdown: "# Packing\n\n- socks", words: 3 },
            refs: [],
          },
        ],
      },
    ];
    render(<ArtifactsPanel messages={doc} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /Packing list · doc/ }));
    expect(screen.getByLabelText("Packing list")).toBeInTheDocument();
    for (const name of ["Share", "Download as Markdown", "Copy Markdown"])
      expect(screen.getByRole("button", { name })).toBeInTheDocument();
    expect(screen.getByText("socks")).toBeInTheDocument();
  });

  it("plays an attached recording in the browser's player", () => {
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    fireEvent.click(screen.getByText("memo.m4a"));
    expect(document.querySelector("audio")).toHaveAttribute("src", "/api/chat-attachments/a3");
  });

  it("writes a length the way a player does", () => {
    expect(fmtLength(7.4)).toBe("0:07");
    expect(fmtLength(272)).toBe("4:32");
    expect(fmtLength(3729)).toBe("1:02:09");
  });

  it("shows each video as a still from it under a play badge, with its length", async () => {
    // The render's card was stored while it rendered: its length comes from its status.
    const status = vi
      .spyOn(api, "getGeneratedVideo")
      .mockResolvedValue({ duration_s: 42, status: "ready" } as VideoStatus);
    const videos = [
      userMessage("clip", [
        { id: "v1", filename: "walk.mp4", media_type: "video/mp4", size_bytes: 10 },
      ]),
      {
        ...streamingAssistant(),
        streaming: false,
        views: [
          {
            view: "generated_video",
            surface: "inline" as const,
            data: { video_id: "gv1", title: "Signal and Noise", width: 1920, height: 1080 },
            refs: [],
          },
          {
            view: "video_analysis",
            surface: "inline" as const,
            data: {
              attachment_id: "v2",
              source: "chat",
              filename: "dog.mov",
              duration_ms: 75000,
              frames: [{ t_ms: 0, caption: "a dog", thumb_id: "f0" }],
            },
            refs: [],
          },
          {
            view: "video_analysis",
            surface: "inline" as const,
            data: {
              source: "stream",
              stream_url: "https://example.test/live",
              filename: "Live",
              frames: [{ t_ms: 0, caption: "x", thumb_data_uri: "data:image/jpeg;base64,AA" }],
            },
            refs: [],
          },
        ],
      },
    ];
    render(<ArtifactsPanel messages={videos} onClose={vi.fn()} />);
    const tile = (name: string) => screen.getByRole("button", { name }) as HTMLElement;
    const made = await waitFor(() => tile("Signal and Noise · video · made in this chat · 0:42"));
    expect(status).toHaveBeenCalledWith("gv1");
    expect(made.querySelector(".art-video-length")?.textContent).toBe("0:42");
    expect(made.querySelector("img")).toHaveAttribute("src", "/api/videos/gv1/poster");
    // The render's own shape holds the tile before its poster loads.
    expect(made.style.flexGrow).toBe(String(1920 / 1080));
    expect(made.querySelector(".art-video-play")).not.toBeNull();
    expect(made.querySelector(".art-video-title")?.textContent).toBe("Signal and Noise");
    expect(tile("dog.mov · video · made in this chat · 1:15").querySelector("img")).toHaveAttribute(
      "src",
      "/api/chat-attachments/v2/thumb/f0",
    );
    expect(tile("Live · video · made in this chat").querySelector("img")).toHaveAttribute(
      "src",
      "data:image/jpeg;base64,AA",
    );
    // A bare upload has no served still: the clip itself, paused early, learns its shape.
    const upload = tile("walk.mp4 · video · you attached");
    expect(upload.querySelector(".art-video-length")).toBeNull();
    // The owner's clip wears the mark top-left, clear of its length top-right.
    expect(upload).toHaveClass("art-tile-mine");
    expect(upload.querySelector(".art-tile-mark")).not.toBeNull();
    expect(upload.querySelector(".art-tile-tag-end")).toBeNull();
    expect(made).not.toHaveClass("art-tile-mine");
    const clip = upload.querySelector("video") as HTMLVideoElement;
    expect(clip).toHaveAttribute("src", "/api/chat-attachments/v1#t=0.1");
    // Its small first frame shows before the clip's header arrives.
    expect(clip).toHaveAttribute("poster", "/api/chat-attachments/v1/small/640");
    Object.defineProperty(clip, "videoWidth", { value: 720 });
    Object.defineProperty(clip, "videoHeight", { value: 1280 });
    Object.defineProperty(clip, "duration", { value: 9.6 });
    fireEvent.loadedMetadata(clip);
    expect(upload.style.flexGrow).toBe(String(720 / 1280));
    expect(upload.querySelector(".art-video-length")?.textContent).toBe("0:10");
    // A poster that won't load falls back to the glyph card.
    fireEvent.error(made.querySelector("img") as HTMLImageElement);
    expect(made.querySelector(".art-card-kind")?.textContent).toBe("video");
  });

  it("shelves a recording of narration lines as one tile that opens on its lines", () => {
    render(
      <ArtifactsPanel
        messages={[
          {
            ...streamingAssistant(),
            streaming: false,
            views: [
              {
                view: "narration_lines",
                surface: "inline" as const,
                data: {
                  manifest_id: "m1",
                  // Past the chat card's fold, so the panel's own every-line view shows.
                  lines: [
                    { name: "n1.wav", text: "Once upon a time.", duration_s: 2 },
                    { name: "n2.wav", text: "A fox.", duration_s: 1 },
                    { name: "n3.wav", text: "A hen.", duration_s: 1 },
                    { name: "n4.wav", text: "A chase.", duration_s: 1 },
                    { name: "n5.wav", text: "The end.", duration_s: 1 },
                  ],
                },
                refs: [],
              },
            ],
          },
        ]}
        onClose={vi.fn()}
      />,
    );
    const name = "5 narration lines · Once upon a time. · audio · made in this chat";
    const tile = screen.getByRole("button", { name });
    expect(tile.querySelector(".art-card-wave")).toBeNull();
    fireEvent.click(tile);
    expect(screen.getByText("Narration · 5 lines")).toBeInTheDocument();
    expect(screen.getByText("The end.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
  });

  it("draws an audio tile's waveform from its own sound", async () => {
    const fetchUpload = vi.spyOn(api, "fetchChatAttachment").mockResolvedValue(new Blob(["x"]));
    const fetchTrack = vi.spyOn(api, "fetchMusicAudio").mockResolvedValue(new Blob(["y"]));
    vi.mocked(loadPeaks).mockImplementation(async (key, fetchBlob) => {
      await fetchBlob();
      return key === "att:s1" ? [0.2, 1, 0.5] : [1, 0.4];
    });
    render(
      <ArtifactsPanel
        messages={[
          userMessage("memo", [
            { id: "s1", filename: "memo.m4a", media_type: "audio/mp4", size_bytes: 1 },
          ]),
          {
            ...streamingAssistant(),
            streaming: false,
            views: [
              {
                view: "generated_music",
                surface: "inline" as const,
                data: { music_id: "m1", prompt: "lofi" },
                refs: [],
              },
            ],
          },
        ]}
        onClose={vi.fn()}
      />,
    );
    const memo = screen.getByRole("button", { name: "memo.m4a · audio · you attached" });
    const track = screen.getByRole("button", { name: "lofi · audio · made in this chat" });
    await waitFor(() => expect(memo.querySelectorAll(".art-card-wave rect")).toHaveLength(3));
    await waitFor(() => expect(track.querySelectorAll(".art-card-wave rect")).toHaveLength(2));
    expect(fetchUpload).toHaveBeenCalledWith("s1");
    expect(fetchTrack).toHaveBeenCalledWith("m1");
    // The title gives up a line to the wave.
    expect(memo.querySelector(".art-card-title")).toHaveClass("art-card-title-short");
  });

  it("keeps a plain card when the sound can't be read", async () => {
    vi.mocked(loadPeaks).mockResolvedValue(null);
    render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
    const memo = screen.getByRole("button", { name: "memo.m4a · audio · you attached" });
    await waitFor(() => expect(loadPeaks).toHaveBeenCalledWith("att:a3", expect.any(Function)));
    // Let the loader's answer land before looking.
    await act(async () => {});
    expect(memo.querySelector(".art-card-wave")).toBeNull();
  });

  it("skips the waveform of an upload too big to decode, without fetching it", () => {
    vi.mocked(loadPeaks).mockClear();
    render(
      <ArtifactsPanel
        messages={[
          userMessage("long", [
            { id: "big", filename: "meeting.m4a", media_type: "audio/mp4", size_bytes: 9e9 },
          ]),
        ]}
        onClose={vi.fn()}
      />,
    );
    expect(vi.mocked(loadPeaks).mock.calls).toEqual([]);
  });

  it("keeps the owner's mark on the analysis that stands for their clip", () => {
    render(
      <ArtifactsPanel
        messages={[
          userMessage("what's in this", [
            { id: "v9", filename: "cat.mov", media_type: "video/quicktime", size_bytes: 1 },
          ]),
          {
            ...streamingAssistant(),
            streaming: false,
            views: [
              {
                view: "video_analysis",
                surface: "inline" as const,
                data: {
                  attachment_id: "v9",
                  source: "chat",
                  filename: "cat.mov",
                  duration_ms: 5000,
                  frames: [{ t_ms: 0, caption: "a cat", thumb_id: "f0" }],
                },
                refs: [],
              },
            ],
          },
        ]}
        onClose={vi.fn()}
      />,
    );
    const tile = screen.getByRole("button", { name: "cat.mov · video · you attached · 0:05" });
    expect(tile).toHaveClass("art-tile-mine");
    expect(tile.querySelector(".art-tile-mark")).not.toBeNull();
    // A still that won't load falls back to the glyph card, and the tag moves off its glyph.
    fireEvent.error(tile.querySelector("img") as HTMLImageElement);
    expect(tile.querySelector(".art-tile-mark.art-tile-tag-end")).not.toBeNull();
  });

  it("waits out a render still running, then gains its poster and length", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const status = vi
      .spyOn(api, "getGeneratedVideo")
      .mockResolvedValueOnce({ status: "rendering", duration_s: null } as VideoStatus)
      .mockResolvedValue({ status: "ready", duration_s: 8 } as VideoStatus);
    render(
      <ArtifactsPanel
        messages={renderTurn({ video_id: "gv2", title: "Take two", status: "rendering" })}
        onClose={vi.fn()}
      />,
    );
    // No poster yet (its route 404s mid-render): the glyph card, not a broken picture.
    const tile = screen.getByRole("button", { name: "Take two · video · made in this chat" });
    expect(tile.querySelector("img")).toBeNull();
    expect(tile.querySelector(".art-card-kind")?.textContent).toBe("video");
    await vi.advanceTimersByTimeAsync(5000);
    await waitFor(() =>
      expect(tile.querySelector("img")).toHaveAttribute("src", "/api/videos/gv2/poster"),
    );
    expect(tile.querySelector(".art-video-length")?.textContent).toBe("0:08");
    expect(status).toHaveBeenCalledTimes(2);
    // Ready ends the polling.
    await vi.advanceTimersByTimeAsync(15000);
    expect(status).toHaveBeenCalledTimes(2);
  });

  it("stops asking when the panel goes, and never asks after a failed render", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const status = vi
      .spyOn(api, "getGeneratedVideo")
      .mockResolvedValue({ status: "rendering", duration_s: null } as VideoStatus);
    const { unmount } = render(
      <ArtifactsPanel
        messages={[
          ...renderTurn({ video_id: "gv5", title: "Busy", status: "rendering" }),
          ...renderTurn({ video_id: "gv6", title: "Broke", status: "failed" }),
        ]}
        onClose={vi.fn()}
      />,
    );
    await waitFor(() => expect(status).toHaveBeenCalledTimes(1));
    expect(status).toHaveBeenCalledWith("gv5");
    unmount();
    await vi.advanceTimersByTimeAsync(15000);
    expect(status).toHaveBeenCalledTimes(1);
  });

  it("asks nothing of a render whose card already says it finished, and how long", () => {
    const status = vi.spyOn(api, "getGeneratedVideo");
    render(
      <ArtifactsPanel
        messages={renderTurn({ video_id: "gv3", title: "Done", status: "ready", duration_s: 65 })}
        onClose={vi.fn()}
      />,
    );
    const tile = screen.getByRole("button", { name: "Done · video · made in this chat · 1:05" });
    expect(tile.querySelector("img")).toHaveAttribute("src", "/api/videos/gv3/poster");
    expect(status).not.toHaveBeenCalled();
  });

  it("keeps the card when a render's status can't be read", async () => {
    const status = vi.spyOn(api, "getGeneratedVideo").mockRejectedValue(new Error("offline"));
    render(
      <ArtifactsPanel
        messages={renderTurn({ video_id: "gv4", title: "Lost" })}
        onClose={vi.fn()}
      />,
    );
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await waitFor(() => expect(status).toHaveBeenCalled());
    // A few retries, then it gives up rather than polling a dead box forever.
    await vi.advanceTimersByTimeAsync(60000);
    expect(status).toHaveBeenCalledTimes(5);
    const tile = screen.getByRole("button", { name: "Lost · video · made in this chat" });
    expect(tile.querySelector(".art-card-kind")?.textContent).toBe("video");
  });

  it("closes back to the chat", () => {
    const onClose = vi.fn();
    render(<ArtifactsPanel messages={messages} onClose={onClose} />);
    fireEvent.click(screen.getByRole("button", { name: "Back to chat" }));
    expect(onClose).toHaveBeenCalled();
  });

  describe("labels", () => {
    const labelled = [
      {
        key: "img:g1",
        name: "Fox hero",
        note: "the poster base",
        role: "final" as const,
        source_for: "",
      },
      { key: "att:a3", name: "", note: "kitchen memo", role: "" as const, source_for: "" },
    ];

    it("shows names and finals, and filters by search and Finals", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue(labelled);
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      expect(await screen.findByText("Fox hero")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /^Fox hero · .* · final$/ })).toBeInTheDocument();

      fireEvent.change(screen.getByLabelText("Search artifacts"), { target: { value: "kitchen" } });
      expect(screen.getByRole("button", { name: /^memo\.m4a/ })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Fox hero/ })).toBeNull();

      fireEvent.change(screen.getByLabelText("Search artifacts"), { target: { value: "" } });
      fireEvent.click(screen.getByRole("button", { name: "Finals" }));
      expect(screen.getByRole("button", { name: /^Fox hero/ })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^memo\.m4a/ })).toBeNull();

      fireEvent.change(screen.getByLabelText("Search artifacts"), { target: { value: "zebra" } });
      expect(screen.getByText("Nothing matches.")).toBeInTheDocument();
    });

    it("says when neither finals nor sources exist with both chips on", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      fireEvent.click(await screen.findByRole("button", { name: "Finals" }));
      fireEvent.click(screen.getByRole("button", { name: "Sources" }));
      expect(screen.getByText(/^No finals or sources yet\./)).toBeInTheDocument();
    });

    it("marks final and names a still from the viewer", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
      const set = vi.spyOn(api, "setArtifactLabel").mockImplementation(async (_sid, c) => ({
        name: "",
        note: "",
        role: "",
        source_for: "",
        ...c,
      }));
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      fireEvent.click(await screen.findByRole("button", { name: /^a fox · / }));

      fireEvent.click(screen.getByRole("button", { name: "Final", pressed: false }));
      expect(set).toHaveBeenLastCalledWith("s1", { key: "img:g1", role: "final" });
      expect(
        await screen.findByRole("button", { name: "Final", pressed: true }),
      ).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Name" }));
      fireEvent.change(screen.getByLabelText("Name"), { target: { value: " Fox hero " } });
      fireEvent.change(screen.getByLabelText("Note"), { target: { value: "base" } });
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect(set).toHaveBeenLastCalledWith("s1", { key: "img:g1", name: "Fox hero", note: "base" });
      await waitFor(() => expect(screen.getAllByText("Fox hero").length).toBeGreaterThan(0));
    });

    it("tags an artifact Keep apart from Final, and marks its tile Kept", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
      const set = vi.spyOn(api, "setArtifactLabel").mockImplementation(async (_sid, c) => ({
        name: "",
        note: "",
        role: "",
        source_for: "",
        ...c,
      }));
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      fireEvent.click(await screen.findByRole("button", { name: /^a fox · / }));
      fireEvent.click(screen.getByRole("button", { name: "Keep" }));
      expect(set).toHaveBeenLastCalledWith("s1", { key: "img:g1", kept: true });
      const keptBtn = await screen.findByRole("button", { name: "Kept" });
      expect(keptBtn).toHaveAttribute("aria-pressed", "true");
      // Final stays its own tag.
      expect(screen.getByRole("button", { name: "Final", pressed: false })).toBeInTheDocument();
      // The shelf's tile under the viewer wears the tag too.
      await waitFor(() =>
        expect(document.querySelector(".art-tile-kept")?.textContent).toBe("Kept"),
      );
    });

    it("links a source to the chat's final, and lists it under the final", async () => {
      const final = "report:Why foxes?:21";
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([
        { key: final, name: "", note: "", role: "final", source_for: "" },
        { key: "att:a3", name: "", note: "", role: "source", source_for: final },
      ]);
      const set = vi.spyOn(api, "setArtifactLabel").mockImplementation(async (_sid, c) => ({
        name: "",
        note: "",
        role: "",
        source_for: "",
        ...c,
      }));
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      expect(
        await screen.findByRole("button", { name: /^Why foxes\? · .* · final$/ }),
      ).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Sources" }));
      expect(screen.getByRole("button", { name: /^memo\.m4a.* · source$/ })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^Why foxes\?/ })).toBeNull();
      // Finals on too shows both, the final with its source.
      fireEvent.click(screen.getByRole("button", { name: "Finals" }));
      expect(screen.getByRole("button", { name: /^memo\.m4a.* · source$/ })).toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: /^Why foxes\? · .* · final$/ }),
      ).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /^a fox · / })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Finals" }));
      fireEvent.click(screen.getByRole("button", { name: "Sources" }));

      // With one final in the chat, Source on a still links it there at once.
      fireEvent.click(screen.getByRole("button", { name: /^a fox · / }));
      fireEvent.click(screen.getByRole("button", { name: "Source", pressed: false }));
      expect(set).toHaveBeenLastCalledWith("s1", {
        key: "img:g1",
        role: "source",
        source_for: final,
      });
      expect(
        await screen.findByRole("button", { name: "Source", pressed: true }),
      ).toBeInTheDocument();
      expect(screen.getByRole("combobox")).toHaveValue(final);
      fireEvent.change(screen.getByRole("combobox"), { target: { value: "" } });
      expect(set).toHaveBeenLastCalledWith("s1", { key: "img:g1", source_for: "" });
      fireEvent.keyDown(document, { key: "Escape" });

      // The final lists what it was built from, and a source opened there goes Back to it.
      fireEvent.click(screen.getByRole("button", { name: /^Why foxes\?/ }));
      expect(screen.getByText(/^Built from · /)).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: /^memo\.m4a/ }));
      expect(screen.getByRole("button", { name: "Back" })).toBeInTheDocument();
    });

    it("opens a picture final's sources from its viewer", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([
        { key: "img:g1", name: "", note: "", role: "final", source_for: "" },
        { key: "att:a3", name: "", note: "", role: "source", source_for: "img:g1" },
      ]);
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      fireEvent.click(await screen.findByRole("button", { name: /^a fox · .* · final$/ }));
      fireEvent.click(screen.getByRole("button", { name: "Built from · 1" }));
      expect(document.querySelector(".fb-lightbox")).toBeNull();
      expect(screen.getByText("Built from · 1")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /^memo\.m4a/ })).toBeInTheDocument();
    });

    it("labels a report on its card, and offers nothing without a saved chat", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
      const set = vi.spyOn(api, "setArtifactLabel").mockImplementation(async (_sid, c) => ({
        name: "",
        note: "",
        role: "",
        source_for: "",
        ...c,
      }));
      const { unmount } = render(
        <ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />,
      );
      fireEvent.click(await screen.findByRole("button", { name: /^Why foxes\?/ }));
      fireEvent.click(screen.getByRole("button", { name: "Final", pressed: false }));
      expect(set).toHaveBeenCalledWith("s1", { key: "report:Why foxes?:21", role: "final" });
      unmount();

      render(<ArtifactsPanel messages={messages} onClose={vi.fn()} />);
      expect(screen.queryByLabelText("Search artifacts")).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: /^Why foxes\?/ }));
      expect(screen.queryByRole("button", { name: "Final", pressed: false })).toBeNull();
    });

    it("lets the newest Final tap win when replies arrive out of order", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
      const replies: ((v: unknown) => void)[] = [];
      vi.spyOn(api, "setArtifactLabel").mockImplementation(
        (_sid, c) =>
          new Promise((res) => {
            replies.push(() => res({ name: "", note: "", role: "", source_for: "", ...c }));
          }),
      );
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      fireEvent.click(await screen.findByRole("button", { name: /^Why foxes\?/ }));
      fireEvent.click(screen.getByRole("button", { name: "Final", pressed: false }));
      fireEvent.click(screen.getByRole("button", { name: "Final", pressed: true }));
      await act(async () => {
        replies[1]?.(undefined);
        replies[0]?.(undefined);
      });
      expect(screen.getByRole("button", { name: "Final", pressed: false })).toBeInTheDocument();
    });

    it("keeps a Final whose save landed before an older read came back", async () => {
      let read: (rows: unknown) => void = () => {};
      vi.spyOn(api, "listArtifactLabels").mockImplementation(
        () =>
          new Promise((res) => {
            read = res as (rows: unknown) => void;
          }),
      );
      vi.spyOn(api, "setArtifactLabel").mockImplementation(async (_sid, c) => ({
        name: "",
        note: "",
        role: "",
        source_for: "",
        ...c,
      }));
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      fireEvent.click(screen.getByRole("button", { name: /^Why foxes\?/ }));
      fireEvent.click(screen.getByRole("button", { name: "Final", pressed: false }));
      await act(async () => {});
      await act(async () => read([]));
      expect(screen.getByRole("button", { name: "Final", pressed: true })).toBeInTheDocument();
    });

    it("says why a refused save didn't stick, and puts back the box's value", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
      vi.spyOn(api, "setArtifactLabel").mockRejectedValue(
        new ApiError(409, "labeled under a scope this chat no longer has"),
      );
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      fireEvent.click(await screen.findByRole("button", { name: /^Why foxes\?/ }));
      fireEvent.click(screen.getByRole("button", { name: "Final", pressed: false }));
      expect(await screen.findByRole("alert")).toHaveTextContent(/no longer has/);
      expect(screen.getByRole("button", { name: "Final", pressed: false })).toBeInTheDocument();
    });

    it("opens a tile's Final / Source / Name menu on a long press, and the tap after it is eaten", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
        const set = vi.spyOn(api, "setArtifactLabel").mockImplementation(async (_sid, c) => ({
          name: "",
          note: "",
          role: "",
          source_for: "",
          ...c,
        }));
        render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
        const tile = await screen.findByRole("button", { name: /^Why foxes\?/ });
        fireEvent.pointerDown(tile, { button: 0, clientX: 5, clientY: 5 });
        act(() => {
          vi.advanceTimersByTime(600);
        });
        fireEvent.pointerUp(tile);
        fireEvent.click(tile);
        const sheet = screen.getByRole("dialog");
        expect(sheet).toHaveAccessibleName("Why foxes?");
        fireEvent.click(within(sheet).getByRole("button", { name: "Final", pressed: false }));
        expect(set).toHaveBeenCalledWith("s1", { key: "report:Why foxes?:21", role: "final" });
        fireEvent.click(within(sheet).getByRole("button", { name: "Open" }));
        expect(screen.queryByRole("dialog")).toBeNull();
        expect(screen.getByRole("button", { name: "Back to artifacts" })).toBeInTheDocument();
      } finally {
        vi.useRealTimers();
      }
    });

    it("downloads a video from its menu", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([
        {
          key: "genvideo:gv1",
          name: "Launch (final)",
          note: "",
          role: "final",
          source_for: "",
          kept: false,
        },
      ]);
      vi.spyOn(api, "getGeneratedVideo").mockResolvedValue({ status: "ready" } as VideoStatus);
      const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
      render(
        <ArtifactsPanel
          messages={renderTurn({ video_id: "gv1", title: "Every launch" })}
          sessionId="s1"
          onClose={vi.fn()}
        />,
      );
      fireEvent.contextMenu(await screen.findByRole("button", { name: /^Launch \(final\)/ }));
      fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Download" }));
      const a = click.mock.contexts[0] as HTMLAnchorElement;
      expect(a.getAttribute("href")).toBe("/api/videos/gv1/download");
      expect(a.download).toBe("launch-final.mp4");
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("offers no Download for a plan, which is no one file", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
      const plan = [
        {
          ...streamingAssistant(),
          streaming: false,
          views: [
            {
              view: "plan_card",
              surface: "inline" as const,
              data: { plan_id: "p1", title: "Trip", status: "active", tasks: [] },
              refs: [],
            },
          ],
        },
      ];
      render(<ArtifactsPanel messages={plan} sessionId="s1" onClose={vi.fn()} />);
      fireEvent.contextMenu(await screen.findByRole("button", { name: /^Trip/ }));
      expect(
        within(screen.getByRole("dialog")).queryByRole("button", { name: "Download" }),
      ).toBeNull();
    });

    it("lets a scroll that starts on a tile pass, and a right-click open the menu", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
        render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
        const tile = await screen.findByRole("button", { name: /^Why foxes\?/ });
        fireEvent.pointerDown(tile, { button: 0, clientX: 5, clientY: 5 });
        fireEvent.pointerMove(tile, { clientX: 5, clientY: 40 });
        act(() => {
          vi.advanceTimersByTime(600);
        });
        expect(screen.queryByRole("dialog")).toBeNull();
        fireEvent.contextMenu(tile);
        expect(screen.getByRole("dialog")).toBeInTheDocument();
      } finally {
        vi.useRealTimers();
      }
    });

    it("opens the menu on every right-click, and closes it at once on Escape", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      const tile = await screen.findByRole("button", { name: /^Why foxes\?/ });
      for (let i = 0; i < 2; i++) {
        fireEvent.pointerDown(tile, { button: 2, isPrimary: true });
        fireEvent.contextMenu(tile);
        expect(screen.getByRole("dialog")).toBeInTheDocument();
        fireEvent.keyDown(window, { key: "Escape" });
        expect(screen.queryByRole("dialog")).toBeNull();
      }
    });

    it("cancels only the edit when Escape is pressed in the menu's name field", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
      render(<ArtifactsPanel messages={messages} sessionId="s1" onClose={vi.fn()} />);
      fireEvent.contextMenu(await screen.findByRole("button", { name: /^Why foxes\?/ }));
      fireEvent.click(screen.getByRole("button", { name: "Name" }));
      fireEvent.keyDown(screen.getByLabelText("Name"), { key: "Escape" });
      expect(screen.queryByLabelText("Name")).toBeNull();
      expect(screen.getByRole("dialog")).toBeInTheDocument();
    });

    it("offers no label bar for a key longer than the box takes", () => {
      expect(canLabel(`doc:${"x".repeat(396)}`)).toBe(true);
      expect(canLabel(`doc:${"x".repeat(397)}`)).toBe(false);
    });

    it("starts the fields over when the viewer pages to another still", async () => {
      vi.spyOn(api, "listArtifactLabels").mockResolvedValue([]);
      const two = [
        {
          ...streamingAssistant(),
          streaming: false,
          views: ["g1", "g2"].map((id) => ({
            view: "generated_image",
            surface: "inline" as const,
            data: { image_id: id, prompt: `pic ${id}` },
            refs: [],
          })),
        },
      ];
      render(<ArtifactsPanel messages={two} sessionId="s1" onClose={vi.fn()} />);
      fireEvent.click(await screen.findByRole("button", { name: /^pic g2 · / }));
      fireEvent.click(screen.getByRole("button", { name: "Name" }));
      fireEvent.change(screen.getByLabelText("Name"), { target: { value: "draft" } });
      fireEvent.click(screen.getByRole("button", { name: "Next image" }));
      expect(screen.queryByLabelText("Name")).toBeNull();
      expect(screen.getByText("pic g1")).toBeInTheDocument();
    });
  });
});

it("canKeep refuses what reads its chat: narrations, plans and crop sets", () => {
  for (const key of ["narr:m", "plan:p", "crops:c", "widget:w"]) expect(canKeep(key)).toBe(false);
  for (const key of ["img:a", "doc:Go-bag list", "video:v", "att:x"])
    expect(canKeep(key)).toBe(true);
});
