// The Artifacts shelf's own uploads: files the owner adds to a chat without sending them,
// so jerv is told their names and never loads them (a long video to cast, a track to play).
// One store, because two places start them (the tab's + Add chip and the composer's "Just
// add to Artifacts") and the tab shows both: a tile with a progress bar while each goes up,
// then the file itself, read back from the box until a turn holds it.

import { useEffect, useState, useSyncExternalStore } from "react";
import { api } from "../api/client";
import type { ChatAttachment } from "./types";

export interface ShelfUpload {
  id: string;
  sessionId: string;
  name: string;
  mediaType: string;
  sent: number;
  total: number;
  /** A local preview of a picture or a video while it uploads. */
  preview: string;
  error: string;
}

let uploads: ShelfUpload[] = [];
// What each chat holds on its shelf that no turn has taken yet, as far as this page knows: what
// it uploaded and what the shelf read back. A send takes it for its bubble's "added" lines.
const known = new Map<string, ChatAttachment[]>();
// What a send already took: the box binds it only as that turn is recorded, so a shelf read
// in between still lists it, and must not hand it to the next send too.
const taken = new Set<string>();

function remember(sessionId: string, items: readonly ChatAttachment[]): void {
  const have = known.get(sessionId) ?? [];
  const ids = new Set(have.map((a) => a.id));
  const fresh = items.filter((a) => !ids.has(a.id) && !taken.has(a.id));
  known.set(sessionId, [...have, ...fresh]);
}

/** The shelved files the next turn of `sessionId` takes, forgotten as they go. */
export function takeKnownShelf(sessionId: string): ChatAttachment[] {
  const got = known.get(sessionId) ?? [];
  known.delete(sessionId);
  for (const a of got) taken.add(a.id);
  return got.map((a) => ({ ...a, shelved: true }));
}

/** How a turn that took shelved files reads in later turns' history: their keys, never as
 * media. CACHE CONTRACT: mirrors backend `attachment_content.shelf_history_suffix` and
 * `shelf_name` byte for byte; change both in one PR. */
export function shelfHistorySuffix(attachments: readonly ChatAttachment[]): string {
  const shelved = attachments.filter((a) => a.shelved);
  if (shelved.length === 0) return "";
  const refs = shelved.map((a) => `att:${a.id} (${shelfName(a.filename)})`).join("; ");
  return `\n\n[Added to Artifacts, not sent — ${refs}]`;
}

const SHELF_NAME_MAX = 120;

// Control, format, private-use and surrogate code points and separators read as a space, as in
// Python (not unassigned ones: the two Unicode tables differ there); quotes and brackets go.
// `[...s]` walks code points, as Python does.
function shelfName(filename: string): string {
  const kept = [...filename]
    .filter((c) => !'"[]'.includes(c))
    .map((c) => (/[\p{Cc}\p{Cf}\p{Co}\p{Cs}\p{Z}]/u.test(c) ? " " : c))
    .join("");
  const one = kept
    .split(/[\s\p{Z}]+/u)
    .filter(Boolean)
    .join(" ");
  return [...one].slice(0, SHELF_NAME_MAX).join("") || "untitled";
}
// Bumped as each upload lands, so a shelf reads what the box now holds.
let landed = 0;
const listeners = new Set<() => void>();
let nextId = 0;

function emit(next: ShelfUpload[]): void {
  uploads = next;
  for (const l of listeners) l();
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => listeners.delete(l);
}

const snapshot = () => uploads;
const landedSnapshot = () => landed;

function patch(id: string, change: Partial<ShelfUpload>): void {
  emit(uploads.map((u) => (u.id === id ? { ...u, ...change } : u)));
}

function drop(id: string): void {
  const gone = uploads.find((u) => u.id === id);
  if (gone?.preview) URL.revokeObjectURL(gone.preview);
  emit(uploads.filter((u) => u.id !== id));
}

/** Put `files` on the chat's shelf, one upload each. A failed one stays as a tile that says
 * why until it is dismissed. */
export function shelveFiles(sessionId: string, files: readonly File[]): void {
  for (const file of files) {
    nextId += 1;
    const id = `shelf-${nextId}`;
    const showable = file.type.startsWith("image/") || file.type.startsWith("video/");
    const preview =
      showable && typeof URL.createObjectURL === "function" ? URL.createObjectURL(file) : "";
    emit([
      {
        id,
        sessionId,
        name: file.name || "file",
        mediaType: file.type,
        sent: 0,
        total: file.size,
        preview,
        error: "",
      },
      ...uploads,
    ]);
    api
      .shelveChatFile(sessionId, file, (sent, total) => patch(id, { sent, total }))
      .then(
        (att) => {
          remember(sessionId, [att]);
          landed += 1;
          drop(id);
        },
        (err: unknown) => {
          const why = err instanceof Error && err.message ? err.message : "the upload failed";
          patch(id, { error: why });
        },
      );
  }
}

export function dismissUpload(id: string): void {
  drop(id);
}

/** Whether a file picked in the composer should ask before it goes with the message: one
 * jerv would load into the conversation at a real cost, or one it can't load at all. */
export function asksBeforeSending(file: File): boolean {
  return (
    file.type.startsWith("video/") || file.type.startsWith("audio/") || file.size > ASK_OVER_BYTES
  );
}

const ASK_OVER_BYTES = 20 * 1024 * 1024;

/** What the shelf takes: the box's chat-attachment allowlist (backend
 * `agent.attachments.ALLOWED_MEDIA_TYPES`), so the picker offers nothing it would refuse. */
export const SHELF_ACCEPT = [
  "image/png",
  "image/jpeg",
  "image/webp",
  "image/gif",
  "application/pdf",
  "text/plain",
  "text/markdown",
  "text/csv",
  "application/json",
  "audio/*",
  "video/mp4",
  "video/quicktime",
  "video/webm",
  "video/x-matroska",
  "video/mpeg",
].join(",");

/** This chat's uploads under way, and the files shelved since its last turn (which no message
 * holds yet). Read again as each upload lands and as the chat moves on (`turns`). */
export function useShelf(
  sessionId: string | undefined,
  shown: boolean,
  turns: number,
): { uploading: ShelfUpload[]; pending: ChatAttachment[] } {
  const all = useSyncExternalStore(subscribe, snapshot, snapshot);
  const lands = useSyncExternalStore(subscribe, landedSnapshot, landedSnapshot);
  const [got, setGot] = useState<{ chat: string; items: ChatAttachment[] } | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: turns and lands are re-read triggers
  useEffect(() => {
    if (!sessionId || !shown) return;
    let live = true;
    api.pendingShelf(sessionId).then(
      (items) => {
        if (!live) return;
        // A file a turn has just taken leaves this list before the chat's own messages are
        // read again, so the shelf keeps it until they hold it (`withShelved` drops the twin).
        remember(sessionId, items);
        setGot((prev) => {
          const kept = prev && prev.chat === sessionId ? prev.items : [];
          const fresh = new Set(items.map((a) => a.id));
          return { chat: sessionId, items: [...kept.filter((a) => !fresh.has(a.id)), ...items] };
        });
      },
      // A box without the route shelves nothing; what the panel showed stays.
      () => {},
    );
    return () => {
      live = false;
    };
  }, [sessionId, shown, turns, lands]);
  return {
    uploading: sessionId ? all.filter((u) => u.sessionId === sessionId) : [],
    pending: got && got.chat === sessionId ? got.items : [],
  };
}
