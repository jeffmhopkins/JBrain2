import { afterEach, describe, expect, it, vi } from "vitest";
import { artifactFile, downloadArtifact } from "./artifactDownload";
import type { Artifact } from "./artifacts";

const view = (
  v: string,
  data: Record<string, unknown>,
  kind: Artifact["kind"] = "video",
): Artifact => ({
  key: "k",
  kind,
  origin: "made",
  title: "t",
  view: { view: v, surface: "inline", data, refs: [] },
});

describe("artifactFile", () => {
  it("names a render's original by its label", () => {
    expect(
      artifactFile(
        view("generated_video", { video_id: "gv1" }),
        "SpaceX 2026 — Every Launch (final)",
      ),
    ).toEqual({
      href: "/api/videos/gv1/download",
      name: "spacex-2026-every-launch-final.mp4",
    });
  });

  it("gives a track its own format's extension", () => {
    const flac = view("generated_music", { music_id: "m1", media_type: "audio/flac" }, "audio");
    expect(artifactFile(flac, "Night Drive")).toEqual({
      href: "/api/music/generated/m1/audio",
      name: "night-drive.flac",
    });
  });

  it("keeps an upload's extension through a rename", () => {
    const pdf: Artifact = {
      key: "att:a2",
      kind: "file",
      origin: "upload",
      title: "lab.pdf",
      attachmentId: "a2",
      mediaType: "application/pdf",
    };
    expect(artifactFile(pdf, "lab.pdf")).toEqual({
      href: "/api/chat-attachments/a2",
      name: "lab.pdf",
    });
    expect(artifactFile(pdf, "Blood work")).toEqual({
      href: "/api/chat-attachments/a2",
      name: "Blood work.pdf",
    });
  });

  it("saves a made picture, and a document or report as its text", () => {
    const still: Artifact = {
      key: "img:g1",
      kind: "image",
      origin: "made",
      title: "a fox",
      imageId: "g1",
    };
    expect(artifactFile(still, "a fox")).toEqual({
      href: "/api/images/generated/g1",
      name: "a-fox",
    });
    expect(artifactFile(view("markdown_document", { markdown: "# Hi" }, "document"), "Hi")).toEqual(
      {
        text: "# Hi",
        name: "hi.md",
      },
    );
    expect(artifactFile(view("deep_research_report", { report_md: "x" }, "report"), "")).toEqual({
      text: "x",
      name: "research-report.md",
    });
  });

  it("matches an upload's extension in any case, and cuts a long name clean", () => {
    const jpg: Artifact = {
      key: "att:a9",
      kind: "file",
      origin: "upload",
      title: "IMG_1.JPG",
      attachmentId: "a9",
      mediaType: "image/heic",
    };
    expect(artifactFile(jpg, "beach.jpg")).toMatchObject({ name: "beach.jpg" });
    const long = `${"a".repeat(79)} b`;
    expect(artifactFile(view("generated_video", { video_id: "v" }), long)).toMatchObject({
      name: `${"a".repeat(79)}.mp4`,
    });
  });

  it("offers nothing for a render that failed", () => {
    expect(
      artifactFile(view("generated_video", { video_id: "v", status: "failed" }), "x"),
    ).toBeNull();
  });

  it("offers nothing for what is no one file", () => {
    expect(artifactFile(view("plan_card", { plan_id: "p" }, "plan"), "Plan")).toBeNull();
    expect(
      artifactFile(view("video_analysis", { stream_url: "https://x.test" }), "Live"),
    ).toBeNull();
    expect(
      artifactFile(view("video_analysis", { attachment_id: "v2", filename: "dog.mov" }), "x"),
    ).toEqual({
      href: "/api/chat-attachments/v2",
      name: "dog.mov",
    });
  });
});

describe("downloadArtifact", () => {
  afterEach(() => vi.restoreAllMocks());

  it("clicks a link to the file, named", () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    downloadArtifact({ href: "/api/videos/gv1/download", name: "launch.mp4" });
    const a = click.mock.contexts[0] as HTMLAnchorElement;
    expect(a.getAttribute("href")).toBe("/api/videos/gv1/download");
    expect(a.download).toBe("launch.mp4");
    expect(a.isConnected).toBe(false);
  });
});
