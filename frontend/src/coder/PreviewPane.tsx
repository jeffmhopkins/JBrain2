// The Preview tab (CODER_SESSIONS_PLAN C4; mock docs/mocks/coder-preview/a-split.html): the
// page a session's dev server serves, framed on the split's top half like the Desktop tab.
// The page is sandbox-written script, so it is served on a host of its own, minted fresh each
// time it is turned on (`jbrain.coder.preview`). The frame first loads the api's one-time
// address, which signs it in with a cookie on that host and redirects to the page; a reload
// is then the host's own root. Off until the owner turns it on, and off when the session stops.

import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { ExpandIcon, EyeIcon, RefreshIcon } from "../components/icons";
import type { CoderPreviewState } from "./types";

type Frame = { host: string; src: string; port: number };

function detailOf(err: unknown): string {
  return err instanceof Error ? err.message : "The preview could not be opened.";
}

export function PreviewPane({
  sid,
  full,
  onFull,
}: {
  sid: string;
  /** The page takes the whole stage, the chat set aside. */
  full: boolean;
  onFull: (next: boolean) => void;
}) {
  const [state, setState] = useState<CoderPreviewState | null>(null);
  const [frame, setFrame] = useState<Frame | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pick, setPick] = useState<number | null>(null);
  // Bumped by Reload: the same host, a fresh load of its root.
  const [nonce, setNonce] = useState(0);

  const open = useCallback(
    async (port: number) => {
      setBusy(true);
      setNote(null);
      try {
        const on = await api.coderPreviewOn(sid, port);
        setFrame({ host: on.host, src: on.enter_url, port: on.port });
      } catch (err) {
        setNote(detailOf(err));
      } finally {
        setBusy(false);
      }
    },
    [sid],
  );

  const read = useCallback(async () => {
    setNote(null);
    try {
      const next = await api.coderPreview(sid);
      setState(next);
      setPick((cur) =>
        cur !== null && next.listening.includes(cur) ? cur : (next.listening[0] ?? null),
      );
      // On from an earlier visit: the old frame's host is gone with it, so sign in afresh.
      if (next.on && next.port !== null) await open(next.port);
    } catch (err) {
      setNote(detailOf(err));
    }
  }, [sid, open]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: read once per session
  useEffect(() => {
    void read();
  }, [sid]);

  // Full height needs the frame's bar to undo it, so it never outlives the frame.
  useEffect(() => {
    if (frame === null) onFull(false);
  }, [frame, onFull]);

  async function turnOff() {
    setBusy(true);
    try {
      await api.coderPreviewOff(sid);
    } catch (err) {
      // Still on at the api: keep the frame and say why, rather than re-read and reopen it.
      setNote(detailOf(err));
      return;
    } finally {
      setBusy(false);
    }
    setFrame(null);
    void read();
  }

  if (frame !== null) {
    const ports = state?.listening.includes(frame.port)
      ? state.listening
      : [frame.port, ...(state?.listening ?? [])];
    return (
      <div className="coder-preview">
        <div className="coder-preview-bar">
          <label className="coder-preview-port">
            Port
            <select
              aria-label="Port"
              value={frame.port}
              disabled={busy}
              onChange={(e) => void open(Number(e.target.value))}
            >
              {ports.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </label>
          <span className="coder-preview-grow" />
          <button
            type="button"
            className="coder-preview-ib"
            aria-label="Reload"
            onClick={() => {
              setFrame((f) => (f ? { ...f, src: `https://${f.host}/` } : f));
              setNonce((n) => n + 1);
            }}
          >
            <RefreshIcon size={16} />
          </button>
          <button
            type="button"
            className="coder-preview-ib"
            aria-label={full ? "Show the chat" : "Full height"}
            aria-pressed={full}
            onClick={() => onFull(!full)}
          >
            <ExpandIcon size={16} />
          </button>
          <button
            type="button"
            className="coder-btn"
            disabled={busy}
            onClick={() => void turnOff()}
          >
            Turn off
          </button>
        </div>
        <p className="coder-preview-untrusted">⚠ Untrusted page from the sandbox</p>
        {note !== null && <p className="coder-preview-note">{note}</p>}
        <iframe
          key={`${frame.host}:${nonce}`}
          className="coder-preview-frame"
          title="Session preview"
          src={frame.src}
          // Its own host, so allow-same-origin keeps that host's origin, never the app's;
          // no popups, modals or downloads.
          sandbox="allow-scripts allow-same-origin allow-forms"
          referrerPolicy="no-referrer"
          allow=""
        />
      </div>
    );
  }

  const listening = state?.listening ?? [];
  return (
    <div className="coder-preview coder-preview-off">
      <div className="coder-preview-ic">
        <EyeIcon size={20} />
      </div>
      <b>Preview is off</b>
      <p>Shows the page the sandbox's dev server is serving, here in this frame only.</p>
      {state === null ? (
        note === null && <p className="coder-preview-fine">Checking the sandbox…</p>
      ) : !state.available ? (
        <p className="coder-preview-fine">
          This box has no preview address yet (the tunnel's wildcard name is not set up).
        </p>
      ) : (
        <>
          {listening.length > 0 ? (
            <div className="coder-preview-ports">
              {listening.map((p) => (
                <button
                  key={p}
                  type="button"
                  aria-pressed={pick === p}
                  className={`coder-preview-found${pick === p ? " on" : ""}`}
                  onClick={() => setPick(p)}
                >
                  <span className="coder-preview-dot" aria-hidden="true" />
                  Serving on <b>{p}</b>
                </button>
              ))}
            </div>
          ) : (
            <p className="coder-preview-fine">
              Nothing is serving on ports 5173–5199 yet. Ask the coder to start its dev server.
            </p>
          )}
          <div className="coder-row2">
            <button type="button" className="coder-btn" disabled={busy} onClick={() => void read()}>
              Check again
            </button>
            <button
              type="button"
              className="coder-btn pri"
              disabled={busy || pick === null}
              onClick={() => pick !== null && void open(pick)}
            >
              Turn on preview
            </button>
          </div>
          <p className="coder-preview-fine">
            Its scripts run in your browser, walled off from JBrain. It turns off when the session
            stops.
          </p>
        </>
      )}
      {note !== null && <p className="coder-preview-note">{note}</p>}
    </div>
  );
}
