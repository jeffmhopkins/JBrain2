import { describe, expect, it } from "vitest";
import {
  collectArtifacts,
  isMine,
  isPdf,
  pdfAttachment,
  planProgress,
  planWork,
  shelfMatch,
  withCrew,
  withShelved,
} from "./artifacts";
import { type TranscriptMessage, streamingAssistant, userMessage } from "./transcript";
import type { ViewPayload } from "./types";

const view = (name: string, data: Record<string, unknown>): ViewPayload => ({
  view: name,
  surface: "inline",
  data,
  refs: [],
});

function assistant(...views: ViewPayload[]): TranscriptMessage {
  return { ...streamingAssistant(), streaming: false, views };
}

describe("collectArtifacts", () => {
  it("lists what the chat made and was given, newest first", () => {
    const got = collectArtifacts([
      userMessage("here's a photo", [
        { id: "a1", filename: "dog.jpg", media_type: "image/jpeg", size_bytes: 10 },
      ]),
      assistant(view("generated_image", { image_id: "g1", prompt: "a fox\nin snow" })),
      assistant(view("generated_music", { music_id: "m1", prompt: "lofi, chill" })),
    ]);
    expect(got.map((a) => [a.kind, a.origin, a.title])).toEqual([
      ["audio", "made", "lofi, chill"],
      ["image", "made", "a fox"],
      ["image", "upload", "dog.jpg"],
    ]);
  });

  it("keeps one row per thing however often the chat showed it", () => {
    // A canvas re-shown after each edit, the same track played twice.
    const got = collectArtifacts([
      assistant(view("generated_image", { image_id: "c1", provenance: "canvas" })),
      assistant(view("generated_image", { image_id: "c1", provenance: "canvas" })),
      assistant(
        view("generated_music", { music_id: "m1" }),
        view("generated_music", { music_id: "m1" }),
      ),
    ]);
    expect(got.map((a) => a.key)).toEqual(["music:m1", "img:c1"]);
    expect(got[1]?.title).toBe("Canvas");
    expect(got[1]).toMatchObject({ made: "canvas" });
  });

  it("shelves a widget once, as its newest card, however many runs drew it", () => {
    const run = (image: string) =>
      view("widget_card", {
        widget_id: "w1",
        name: "wheres-the-iss",
        title: "Where's the ISS",
        image_id: image,
      });
    const got = collectArtifacts([
      assistant(run("img-1")),
      assistant(run("img-2")),
      assistant(view("widget_card", { widget_id: "w2", name: "moon-phase", image_id: "m" })),
      assistant(run("img-3")),
    ]);
    expect(got.map((a) => a.key)).toEqual(["widget:w1", "widget:w2"]);
    expect(got[0]).toMatchObject({ kind: "image", made: "widget", title: "Where's the ISS" });
    // The newest card stands for it; its tile reads the widget's newest picture from the store.
    expect(
      "view" in (got[0] as object) && (got[0] as { view: ViewPayload }).view.data.image_id,
    ).toBe("img-3");
    expect(got[1]?.title).toBe("Moon phase");
    // A widget's picture is never a chat attachment, so it can't be one of a widget's files.
    expect(got.some((a) => "attachmentId" in a)).toBe(false);
  });

  it("shelves each recording of narration as one audio tile, however many lines", () => {
    const got = collectArtifacts([
      assistant(
        view("narration_lines", {
          manifest_id: "m-a",
          lines: [{ name: "n1.wav", text: "Once upon a time." }],
        }),
      ),
      assistant(
        view("narration_lines", {
          manifest_id: "m-b",
          lines: [{ name: "n2.wav", text: "Then.\nmore" }, { name: "n3.wav" }],
        }),
        view("narration_lines", { manifest_id: "m-c", lines: [{}, {}, {}] }),
        view("narration_lines", { manifest_id: "m-d", lines: [{ text: "\n  Hi" }] }),
        view("narration_lines", { manifest_id: "m-e", lines: [{ text: "\n  Hi" }, 3] }),
        view("narration_lines", { manifest_id: "m-d", lines: [] }),
        view("narration_lines", { lines: [{ text: "x" }] }),
      ),
    ]);
    // The same keys and titles as the backend's fold (test_artifact_labels).
    expect(got.map((a) => [a.key, a.kind, a.title])).toEqual([
      ["narr:m-e", "audio", "2 narration lines · Hi"],
      ["narr:m-d", "audio", "Narration"],
      ["narr:m-c", "audio", "3 narration lines"],
      ["narr:m-b", "audio", "2 narration lines · Then."],
      ["narr:m-a", "audio", "Once upon a time."],
    ]);
  });

  it("shelves a document once, keeping its newest version", () => {
    const got = collectArtifacts([
      assistant(view("markdown_document", { title: "Packing list", markdown: "- socks" })),
      assistant(view("markdown_document", { title: "Packing list", markdown: "- socks\n- hat" })),
      assistant(view("markdown_document", { title: "Empty", markdown: "" })),
    ]);
    expect(got).toHaveLength(1);
    expect(got[0]).toMatchObject({ key: "doc:Packing list", kind: "document", origin: "made" });
    expect(got[0] && "view" in got[0] ? got[0].view.data.markdown : "").toBe("- socks\n- hat");
  });

  it("shelves a PDF jerv made as its file, opened in the viewer like an uploaded one", () => {
    const got = collectArtifacts([
      userMessage("read this", [
        { id: "u1", filename: "lab.pdf", media_type: "application/pdf", size_bytes: 10 },
      ]),
      assistant(
        view("pdf_document", {
          attachment_id: "p1",
          title: "FOXO3 Gene and Longevity",
          filename: "FOXO3 Gene and Longevity.pdf",
          size_bytes: 2048,
        }),
      ),
    ]);
    expect(got.map((a) => [a.key, a.kind, a.origin, a.title])).toEqual([
      ["att:p1", "file", "made", "FOXO3 Gene and Longevity"],
      ["att:u1", "file", "upload", "lab.pdf"],
    ]);
    expect(got.map(pdfAttachment)).toEqual(["p1", "u1"]);
    expect(got.map(isMine)).toEqual([false, true]);
    expect(got.every(isPdf)).toBe(true);
    // A card with no file behind it shelves nothing.
    expect(collectArtifacts([assistant(view("pdf_document", {}))])).toEqual([]);
  });

  it("classifies uploads by media type", () => {
    const got = collectArtifacts([
      userMessage("files", [
        { id: "p", filename: "lab.pdf", media_type: "application/pdf", size_bytes: 1 },
        { id: "s", filename: "memo.m4a", media_type: "audio/mp4", size_bytes: 1 },
        { id: "v", filename: "clip.mp4", media_type: "video/mp4", size_bytes: 1 },
      ]),
    ]);
    expect(got.map((a) => [a.key, a.kind])).toEqual([
      ["att:v", "video"],
      ["att:s", "audio"],
      ["att:p", "file"],
    ]);
  });

  it("folds an uploaded video into the analysis jerv ran on it", () => {
    const got = collectArtifacts([
      userMessage("what's in this", [
        { id: "v", filename: "clip.mp4", media_type: "video/mp4", size_bytes: 1 },
      ]),
      assistant(view("video_analysis", { attachment_id: "v", filename: "clip.mp4" })),
    ]);
    expect(got.map((a) => [a.key, a.origin])).toEqual([["video:v", "made"]]);
    // It stands for the owner's own clip, so it keeps the upload's mark.
    expect(got.map(isMine)).toEqual([true]);
  });

  it("marks what the owner sent, and only that, as theirs", () => {
    const got = collectArtifacts([
      userMessage("files", [
        { id: "p", filename: "dog.jpg", media_type: "image/jpeg", size_bytes: 1 },
        { id: "s", filename: "memo.m4a", media_type: "audio/mp4", size_bytes: 1 },
      ]),
      assistant(
        view("generated_image", { image_id: "g1" }),
        // An analysis of a clip this chat never received is jerv's alone.
        view("video_analysis", { attachment_id: "elsewhere", filename: "x.mp4" }),
      ),
    ]);
    expect(got.map((a) => [a.key, isMine(a)])).toEqual([
      ["video:elsewhere", false],
      ["img:g1", false],
      ["att:s", true],
      ["att:p", true],
    ]);
  });

  it("never marks a task's read-only copy as something the owner sent", () => {
    const got = withShelved(
      [],
      [
        {
          id: "t",
          filename: "guide.md",
          media_type: "text/markdown",
          size_bytes: 1,
          from_task: true,
        },
      ],
    );
    expect(got.map((a) => [a.key, isMine(a)])).toEqual([["att:t", false]]);
  });

  it("takes reports and crop sets, and ignores views that are not things", () => {
    const got = collectArtifacts([
      assistant(
        view("weather_card", { temp_f: 70 }),
        view("deep_research_report", { question: "Why is the sky blue?", report_md: "# Rayleigh" }),
        view("image_set", { source_id: "g1", label: "faces", crops: [{}, {}] }),
        view("generated_image", {}),
      ),
    ]);
    expect(got.map((a) => [a.kind, a.title])).toEqual([
      ["image", "2 crops · faces"],
      ["report", "Why is the sky blue?"],
    ]);
  });

  it("lists a rendered video once, apart from an uploaded clip's analysis", () => {
    const got = collectArtifacts([
      userMessage("what's in this", [
        { id: "v", filename: "clip.mp4", media_type: "video/mp4", size_bytes: 1 },
      ]),
      assistant(view("video_analysis", { attachment_id: "v", filename: "clip.mp4" })),
      assistant(view("generated_video", { video_id: "r1", title: "Starport at dusk" })),
      assistant(view("generated_video", { video_id: "r1", title: "Starport at dusk" })),
      assistant(view("generated_video", { video_id: "r2" }), view("generated_video", {})),
    ]);
    expect(got.map((a) => [a.key, a.kind, a.title])).toEqual([
      ["genvideo:r2", "video", "Video"],
      ["genvideo:r1", "video", "Starport at dusk"],
      ["video:v", "video", "clip.mp4"],
    ]);
  });

  it("keeps a rendered page apart from the picture it was laid over", () => {
    // The box's "Frog Makeup Photo Edit" chat: an edit, then a page captioning it.
    const got = collectArtifacts([
      assistant(
        view("generated_image", { image_id: "base", kind: "edit", width: 896, height: 1184 }),
        view("generated_image", { image_id: "page", provenance: "html", width: 1800 }),
      ),
    ]);
    expect(got.map((a) => [a.key, "made" in a ? a.made : undefined])).toEqual([
      ["img:page", "page"],
      ["img:base", undefined],
    ]);
  });
});

describe("plans on the shelf", () => {
  const card = (id: string, status: string, tasks: unknown[] | null = [], title = "Trip") =>
    view("plan_card", { plan_id: id, title, status, tasks, body: "" });

  it("shelves each plan once, as its newest write", () => {
    const got = collectArtifacts([
      assistant(card("p1", "not_approved", [{ id: "1", title: "Pack", status: "todo" }])),
      assistant(card("p1", "in_work", [{ id: "1", title: "Pack", status: "done" }])),
    ]);
    expect(got).toHaveLength(1);
    expect(got[0]).toMatchObject({ key: "plan:p1", kind: "plan", origin: "made", title: "Trip" });
    expect(got[0] && planProgress(got[0])).toEqual({ done: 1, total: 1 });
  });

  it("titles a Markdown plan by its heading", () => {
    const got = collectArtifacts([
      assistant(
        view("plan_card", { plan_id: "p0", body: "# Old way\n- [ ] a", status: "approved" }),
      ),
    ]);
    expect(got[0]?.title).toBe("Old way");
    expect(got[0] && planProgress(got[0])).toBeNull();
  });

  it("counts a task's sub-tasks in its place", () => {
    const [plan] = collectArtifacts([
      assistant(
        card("p1", "in_work", [
          {
            id: "1",
            title: "Book",
            status: "active",
            subtasks: [
              { id: "1a", title: "Hotel", status: "done" },
              { id: "1b", title: "Car", status: "todo" },
            ],
          },
          { id: "2", title: "Pack", status: "skipped" },
        ]),
      ),
    ]);
    expect(plan && planProgress(plan)).toEqual({ done: 2, total: 3 });
  });

  it("ties what a plan's step made to that plan, and nothing else", () => {
    const got = collectArtifacts([
      assistant(view("generated_image", { image_id: "before" })),
      // A draft does no work: what its turn shows is not the plan's.
      assistant(card("p1", "not_approved"), view("generated_image", { image_id: "draft" })),
      // Made before the step wrote the plan, in the same turn: still the step's work.
      assistant(
        view("generated_image", { image_id: "s1" }),
        view("markdown_document", { title: "Notes", markdown: "x" }),
        card("p1", "in_work"),
      ),
      // A turn that wrote no plan made nothing for one.
      assistant(view("generated_image", { image_id: "chat" })),
      assistant(card("p2", "in_work"), view("generated_image", { image_id: "s2" })),
    ]);
    const plan = (k: string) => got.find((a) => a.key === k);
    expect(plan("img:s1")).toMatchObject({ plan: "plan:p1" });
    expect(plan("doc:Notes")).toMatchObject({ plan: "plan:p1" });
    expect(plan("img:s2")).toMatchObject({ plan: "plan:p2" });
    for (const k of ["img:before", "img:draft", "img:chat", "plan:p1"])
      expect(plan(k)).not.toHaveProperty("plan");
    expect(planWork(got, "plan:p1").map((a) => a.key)).toEqual(["doc:Notes", "img:s1"]);
  });

  it("keeps a thing's plan when a later turn, or another plan, shows it again", () => {
    const got = collectArtifacts([
      assistant(view("generated_image", { image_id: "c1" }), card("p1", "in_work")),
      assistant(view("generated_image", { image_id: "c1" })),
      assistant(view("generated_image", { image_id: "c1" }), card("p2", "in_work")),
    ]);
    expect(got.find((a) => a.key === "img:c1")).toMatchObject({ plan: "plan:p1" });
  });
});

describe("shelfMatch", () => {
  const a = { key: "img:1", kind: "image", origin: "made", title: "a red fox" } as const;
  it("needs every word in the title, name or note, and the mark when asked", () => {
    const label = { name: "Hero", note: "poster base", role: "" };
    expect(shelfMatch(a, label, "fox POSTER")).toBe(true);
    expect(shelfMatch(a, label, "fox zebra")).toBe(false);
    expect(shelfMatch(a, undefined, "")).toBe(true);
    expect(shelfMatch(a, label, "", ["final"])).toBe(false);
    expect(shelfMatch(a, { ...label, role: "final" }, "hero", ["final"])).toBe(true);
    expect(shelfMatch(a, { ...label, role: "final" }, "", ["source"])).toBe(false);
    expect(shelfMatch(a, { ...label, role: "source" }, "", ["source"])).toBe(true);
    expect(shelfMatch(a, { ...label, role: "final" }, "", ["final", "source"])).toBe(true);
    expect(shelfMatch(a, { ...label, role: "source" }, "", ["final", "source"])).toBe(true);
    expect(shelfMatch(a, label, "", ["final", "source"])).toBe(false);
  });
});

describe("files jerv saved from the web", () => {
  const saved = (data: Record<string, unknown>) => view("saved_file", data);

  it("shelves a saved file under its attachment key, not as the owner's", () => {
    const got = collectArtifacts([
      assistant(
        view("plan_card", { plan_id: "p1", title: "Cheetah video", status: "in_work", tasks: [] }),
        saved({
          attachment_id: "s1",
          filename: "roar.mp3",
          media_type: "audio/mpeg",
          size_bytes: 2048,
          source_url: "https://cdn.example/roar.mp3",
        }),
        saved({ attachment_id: "s2", filename: "run.mp4", media_type: "video/mp4" }),
        saved({ attachment_id: "s3", filename: "report.pdf", media_type: "application/pdf" }),
        saved({ filename: "no-id.pdf", media_type: "application/pdf" }),
      ),
    ]);
    const by = (k: string) => got.find((a) => a.key === k);
    expect(by("att:s1")).toEqual({
      key: "att:s1",
      kind: "audio",
      origin: "web",
      title: "roar.mp3",
      attachmentId: "s1",
      mediaType: "audio/mpeg",
      sizeBytes: 2048,
      plan: "plan:p1",
    });
    expect(by("att:s2")).toMatchObject({ kind: "video", origin: "web" });
    expect(by("att:s3")).toMatchObject({ kind: "file", origin: "web" });
    expect(got).toHaveLength(4);
    for (const k of ["att:s1", "att:s2", "att:s3"]) {
      const a = by(k);
      expect(a && isMine(a)).toBe(false);
    }
  });
});

describe("things kept on the shelf only", () => {
  it("shelves a save_file kept without a chat card like any other", () => {
    const got = collectArtifacts([
      assistant(
        view("saved_file", {
          attachment_id: "q1",
          filename: "source.pdf",
          media_type: "application/pdf",
          shelf_only: true,
        }),
        view("generated_image", { image_id: "q2", provenance: "web_fetch", shelf_only: true }),
      ),
    ]);
    expect(got.map((a) => a.key)).toEqual(["img:q2", "att:q1"]);
  });
});

describe("withCrew", () => {
  it("adds a member's own work after the chat's, marked by it, and drops its plan tie", () => {
    const own = collectArtifacts([
      assistant(view("generated_image", { image_id: "g1", prompt: "a fox" })),
    ]);
    const member = [
      { ...assistant(view("generated_image", { image_id: "g1", prompt: "a fox" })) },
      userMessage("here", [
        { id: "u1", filename: "x.jpg", media_type: "image/jpeg", size_bytes: 1 },
      ]),
      assistant(view("generated_image", { image_id: "g2", prompt: "a heron" })),
    ];
    const out = withCrew(own, [{ name: "Heron page", messages: member }]);
    expect(out.map((a) => a.key)).toEqual(["img:g1", "img:g2"]);
    expect(out[0]?.by).toBeUndefined();
    expect(out[1]?.by).toBe("Heron page");
    expect(out[1] && "plan" in out[1]).toBe(false);
  });
});

describe("withShelved", () => {
  const up = (id: string) => ({
    id,
    filename: `${id}.mp4`,
    media_type: "video/mp4",
    size_bytes: 3,
    shelved: true,
  });

  it("puts what waits for a turn first, newest first, and drops what a message already holds", () => {
    const held = collectArtifacts([userMessage("cast it", [up("v1")])]);
    const out = withShelved(held, [up("v1"), up("v2"), up("v3")]);
    expect(out.map((a) => a.key)).toEqual(["att:v3", "att:v2", "att:v1"]);
    expect(out.every(isMine)).toBe(true);
    expect(withShelved(held, [])).toEqual(held);
  });
});
