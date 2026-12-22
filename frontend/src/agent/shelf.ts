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
        () => {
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
