// The long-press sheet's Download (owner 2026-12-23): the file behind a shelf tile. The same
// URLs the cards' own Download buttons use, so the box serves the same bytes, the original
// over a lighter stream. A video and an upload carry the box's own file name, which a browser
// and the Android app both put ahead of the page's; the label names the rest.

import {
  chatAttachmentUrl,
  generatedImageUrl,
  generatedMusicAudioUrl,
  generatedVideoDownloadUrl,
  musicFileExt,
} from "../api/client";
import type { Artifact } from "./artifacts";

export type ArtifactFile =
  | { href: string; name: string }
  // A document or report lives in the chat as text, not as a file on the box.
  | { text: string; name: string };

const str = (v: unknown): string => (typeof v === "string" ? v : "");

/** A file name from a title: lowercase words joined by dashes, never empty. */
function stem(title: string, fallback: string): string {
  return (
    title
      .toLowerCase()
      .replace(/[^\p{L}\p{N}]+/gu, "-")
      .slice(0, 80)
      .replace(/^-+|-+$/g, "") || fallback
  );
}

/** What Download saves for [a], named [name]; null for what is no one file (a plan, a
 * narration, a set of crops, a video seen only by its link). */
export function artifactFile(a: Artifact, name: string): ArtifactFile | null {
  if (!("view" in a)) {
    if (a.attachmentId) {
      // An upload's own name carries its extension; a rename may have dropped it.
      // A PDF jerv made is titled, not named, so its extension comes from its type.
      const ext =
        a.title.match(/\.[\p{L}\p{N}]{1,8}$/u)?.[0] ??
        ("mediaType" in a && a.mediaType === "application/pdf" ? ".pdf" : "");
      const named = name.toLowerCase().endsWith(ext.toLowerCase()) ? name : `${name}${ext}`;
      return { href: chatAttachmentUrl(a.attachmentId), name: named };
    }
    // No extension: the box's own type picks it, in a browser and in the app alike.
    if (a.kind === "image" && a.imageId)
      return { href: generatedImageUrl(a.imageId), name: stem(name, "image") };
    return null;
  }
  const d = a.view.data;
  // A render that failed has nothing to save. One still rendering may be done by now: the
  // stored card keeps the status it was shown with.
  if (d.status === "failed") return null;
  switch (a.view.view) {
    case "generated_video":
      return {
        href: generatedVideoDownloadUrl(str(d.video_id)),
        name: `${stem(name, "video")}.mp4`,
      };
    case "generated_music":
      return {
        href: generatedMusicAudioUrl(str(d.music_id)),
        name: `${stem(name, "track")}.${musicFileExt(str(d.media_type))}`,
      };
    case "markdown_document":
      return { text: str(d.markdown), name: `${stem(name, "document")}.md` };
    case "deep_research_report":
      return {
        text: str(d.report_md),
        name: `${stem(name, "research-report")}.md`,
      };
    case "video_analysis": {
      const id = str(d.attachment_id);
      return id
        ? {
            href: chatAttachmentUrl(id),
            name: str(d.filename) || stem(name, "video"),
          }
        : null;
    }
    default:
      return null;
  }
}

/** Saves [file] as a link the owner tapped would: the Android app and a browser both take it. */
export function downloadArtifact(file: ArtifactFile): void {
  const url =
    "href" in file
      ? file.href
      : URL.createObjectURL(new Blob([file.text], { type: "text/markdown" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = file.name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Revoked at once, some WebKit builds (an iOS home-screen app) cancel the save.
  if (!("href" in file)) setTimeout(() => URL.revokeObjectURL(url), 1000);
}
