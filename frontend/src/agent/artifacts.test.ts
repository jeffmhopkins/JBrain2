import { describe, expect, it } from "vitest";
import { collectArtifacts, isMine, shelfMatch } from "./artifacts";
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

describe("shelfMatch", () => {
  const a = { key: "img:1", kind: "image", origin: "made", title: "a red fox" } as const;
  it("needs every word in the title, name or note, and a keeper when asked", () => {
    const label = { name: "Hero", note: "poster base", keeper: false };
    expect(shelfMatch(a, label, "fox POSTER", false)).toBe(true);
    expect(shelfMatch(a, label, "fox zebra", false)).toBe(false);
    expect(shelfMatch(a, undefined, "", false)).toBe(true);
    expect(shelfMatch(a, label, "", true)).toBe(false);
    expect(shelfMatch(a, { ...label, keeper: true }, "hero", true)).toBe(true);
  });
});
