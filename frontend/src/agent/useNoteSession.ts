// Which conversation a note has. The notes list is Entry's session picker (the owner's
// ruling of 2026-09-14: *"the default view of entry would be notes. And when you select a
// note, it basically loads a conversation the same as if I had swiped left inside of jerv
// and picked a different conversation"*), and a note names a note — not a session id. This
// is the one hop between them: `GET /notes/{id}/thread`, which answers null for a note the
// box has not read yet rather than 404ing (see `api/notes.py`).
//
// It also carries the thread's STATE, which the route has always returned and this hook
// used to drop on the floor. Dropping it is why the surface told the owner "No
// conversation yet — the box reads a note once it has indexed it" for the whole of the
// first pass: the box was reading the note at that moment, and the one word that said so
// arrived over the wire and was discarded. He reported it as "when first analyzing the
// note, I can't see the thinking trace" — there was nothing to see because the screen
// denied the pass was happening.

//
// The pass itself streams now (REAL_STREAMING_PLAN.md S5): the worker publishes its events
// and the api mirrors the turn, announces it on GET /api/chat/events and serves it as any
// live turn, so the open conversation attaches and shows the thinking as it is written. This
// hook reads the thread's state when the note opens, again whenever a turn in its chat
// starts or ends, and on a clock only while the note has no thread at all.

import { useCallback, useEffect, useState } from "react";
import { type NoteThreadOut, api } from "../api/client";
import type { RunAnnouncement } from "./types";

/** How often to re-ask about a note that has NO thread yet: a note captured seconds ago,
 * still queued behind its own ingest. It reads the thread's state, never what was written;
 * once the thread exists, its turns announce themselves. */
const PENDING_POLL_MS = 2000;

/** How long to keep watching a note that has NO thread yet before giving up and showing
 * the static copy. A thread normally appears within a pass or two of the note being
 * ingested, but it can legitimately never arrive — the worker quiesced by Ops → Update, a
 * dropped `note.ingested`, a note older than note conversations — and an unbounded watch
 * would poll that note every two seconds for as long as the screen is open. */
const PENDING_WATCH_MS = 120_000;

/** How long a dropped announcement stream waits before it opens again. */
const EVENTS_RETRY_MS = 3000;

/** While a pass is running, how often its state is checked anyway. A pass can end with no
 * turn to announce it (the reclaim of one a killed worker left `running`, a pass that failed
 * before it began writing), or between the first read and the announcements opening. The
 * state only: what the pass writes arrives on its stream. */
const STATE_CHECK_MS = 15_000;

/** The thread states the route reports (`models/note_conversation.py`). `running` and
 * `waiting_on_owner` are the live pair; a pass is only IN FLIGHT on the first. */
export type NoteThreadState = "running" | "waiting_on_owner" | "settled" | "failed" | null;

export interface NoteSession {
  /** The note's conversation, once known. */
  sessionId: string | null;
  /** Whether the lookup has answered. Distinguishes "no conversation" from "not looked
   * yet", so the surface never flashes "the box hasn't read this note" at a note whose
   * thread is one tick away. */
  looked: boolean;
  /** The thread's state, or null when it has none. */
  state: NoteThreadState;
  /** When the thread last moved, as the server reports it — "" when it has none. The
   * screen watches THIS to know the transcript may have grown, because `state` alone
   * misses a pass that starts and finishes between two reads (settled → running →
   * settled reads `settled` both times). */
  movedAt: string;
  /** A pass is running on this note right now. The reason the state is carried at all:
   * it is the difference between "the box has not read this" and "the box is reading
   * this", and those are opposite things to tell someone waiting. */
  analysing: boolean;
  /** The note has been looked up and has no thread yet — a note captured seconds ago,
   * still queued behind its own ingest. Watched like `analysing` is, because this is the
   * half of the wait the owner sees FIRST: he writes a note and looks at it. */
  pending: boolean;
}

const BLANK: NoteSession = {
  sessionId: null,
  looked: false,
  state: null,
  movedAt: "",
  analysing: false,
  pending: false,
};

export function useNoteSession(
  noteId: string | null,
  lookup: (noteId: string) => Promise<NoteThreadOut | null> = api.noteThread,
  events: (signal?: AbortSignal) => AsyncIterable<RunAnnouncement> = api.chatEvents,
): NoteSession {
  const [state, setState] = useState<NoteSession>(BLANK);

  const read = useCallback(
    async (id: string, alive: () => boolean): Promise<void> => {
      try {
        const found = await lookup(id);
        if (!alive()) return;
        const threadState = (found?.state ?? null) as NoteThreadState;
        setState({
          sessionId: found?.session_id ?? null,
          looked: true,
          state: threadState,
          movedAt: found?.updated_at ?? "",
          analysing: threadState === "running",
          pending: threadState === null,
        });
      } catch {
        // ADDITIVE, and that is the whole of it: a dropped request is not evidence that
        // the thread vanished. Blanking here (which this did) clobbered `sessionId` and
        // `analysing`, so `watching` went false, the interval was cleared and never
        // re-armed, and the screen fell back to "No conversation yet — the box reads a
        // note once it has indexed it" — the exact sentence this hook exists to stop —
        // over a live, streaming thread, permanently, on one dropped request out of a
        // poll running twice a second on a phone.
        if (alive()) setState((prev) => ({ ...prev, looked: true }));
      }
    },
    [lookup],
  );

  useEffect(() => {
    if (noteId === null) {
      setState(BLANK);
      return;
    }
    // Blank first: the answer for the PREVIOUS note must never be read as this one's.
    setState(BLANK);
    let stale = false;
    const alive = (): boolean => !stale;
    void read(noteId, alive);
    return () => {
      stale = true;
    };
  }, [noteId, read]);

  // A note with no thread yet: re-asked until it has one, so the half of the wait he sees
  // FIRST (he writes a note and looks at it) turns into the pass on its own. Capped, because
  // a thread that never arrives would otherwise be asked about forever.
  useEffect(() => {
    if (noteId === null || !state.looked || !state.pending) return;
    let stale = false;
    const alive = (): boolean => !stale;
    const until = Date.now() + PENDING_WATCH_MS;
    const timer = window.setInterval(() => {
      if (Date.now() > until) {
        window.clearInterval(timer);
        return;
      }
      if (document.visibilityState === "hidden") return;
      void read(noteId, alive);
    }, PENDING_POLL_MS);
    return () => {
      stale = true;
      window.clearInterval(timer);
    };
  }, [noteId, state.looked, state.pending, read]);

  // Every way this thread gains turns runs somewhere this client did not start them: the
  // unattended pass in the worker, and the re-reading his own reply triggers. Each one is
  // announced as it starts and ends, so the state is read then, and once more whenever the
  // announcements come back after a drop or the screen is looked at again, for a turn that
  // went by unheard.
  const sessionId = state.sessionId;
  useEffect(() => {
    if (noteId === null || sessionId === null) return;
    let stale = false;
    const alive = (): boolean => !stale;
    const controller = new AbortController();
    let retry: number | undefined;
    const listen = async (): Promise<void> => {
      // Read as the announcements open, so a turn that ended before they did is caught.
      void read(noteId, alive);
      try {
        for await (const ev of events(controller.signal)) {
          if (ev.session_id === sessionId) void read(noteId, alive);
        }
      } catch {
        // Dropped or refused: listen again below, and catch up when it is back.
      }
      if (!stale) retry = window.setTimeout(() => void listen(), EVENTS_RETRY_MS);
    };
    void listen();
    const onVisible = (): void => {
      if (document.visibilityState === "visible") void read(noteId, alive);
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      stale = true;
      controller.abort();
      if (retry !== undefined) window.clearTimeout(retry);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [noteId, sessionId, events, read]);

  const analysing = state.analysing;
  useEffect(() => {
    if (noteId === null || !analysing) return;
    let stale = false;
    const alive = (): boolean => !stale;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "hidden") void read(noteId, alive);
    }, STATE_CHECK_MS);
    return () => {
      stale = true;
      window.clearInterval(timer);
    };
  }, [noteId, analysing, read]);

  return state;
}
