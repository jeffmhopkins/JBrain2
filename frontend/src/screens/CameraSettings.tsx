// Settings → Devices → Cameras: the owner's LAN pan/tilt cameras jerv looks through
// (docs/plans/LAN_CAMERAS_PLAN.md). Add, edit, remove, and Test one, all from here: the box
// never echoes a password back, so an edit that leaves it blank keeps the saved one.

import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  type CameraInput,
  type CameraSetting,
  type CameraTestResult,
  api,
} from "../api/client";

interface Draft {
  id?: string;
  name: string;
  host: string;
  user: string;
  password: string;
}

const BLANK: Draft = { name: "", host: "", user: "root", password: "" };

function saveError(e: unknown): string {
  if (e instanceof ApiError && e.status === 422) return e.message;
  return "Could not save.";
}

// What the box keeps of a camera, without a password: the save keeps each saved one's.
function kept(c: CameraSetting): CameraInput {
  return { id: c.id, name: c.name, host: c.host, user: c.user };
}

function asInput(d: Draft): CameraInput {
  const input: CameraInput = { name: d.name.trim(), host: d.host.trim(), user: d.user.trim() };
  if (d.id) input.id = d.id;
  if (d.password) input.password = d.password;
  return input;
}

export function CameraSettings() {
  const [cameras, setCameras] = useState<CameraSetting[] | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [test, setTest] = useState<CameraTestResult | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    void api
      .getCameras()
      .then((list) => {
        if (mounted.current) setCameras(list);
      })
      .catch(() => {
        if (mounted.current) setCameras([]);
      });
    return () => {
      mounted.current = false;
    };
  }, []);

  function open(next: Draft) {
    setDraft(next);
    setError(null);
    setTest(null);
    setRemoving(null);
  }

  function save(list: CameraInput[], after?: () => void) {
    setBusy(true);
    setError(null);
    void api
      .saveCameras(list)
      .then((saved) => {
        if (!mounted.current) return;
        setCameras(saved);
        after?.();
      })
      .catch((e: unknown) => {
        if (mounted.current) setError(saveError(e));
      })
      .finally(() => {
        if (mounted.current) setBusy(false);
      });
  }

  function saveDraft() {
    if (draft === null || cameras === null) return;
    const mine = asInput(draft);
    const list = draft.id
      ? cameras.map((c) => (c.id === draft.id ? mine : kept(c)))
      : [...cameras.map(kept), mine];
    save(list, () => setDraft(null));
  }

  function remove(id: string) {
    if (cameras === null) return;
    setRemoving(null);
    save(cameras.filter((c) => c.id !== id).map(kept));
  }

  function runTest() {
    if (draft === null) return;
    setTesting(true);
    setTest(null);
    void api
      .testCamera(asInput(draft))
      .then((result) => {
        if (mounted.current) setTest(result);
      })
      .catch((e: unknown) => {
        if (mounted.current) setTest({ ...EMPTY_TEST, detail: saveError(e) });
      })
      .finally(() => {
        if (mounted.current) setTesting(false);
      });
  }

  const editingSaved = draft?.id ? cameras?.find((c) => c.id === draft.id) : undefined;
  const complete = Boolean(draft?.name.trim() && draft.host.trim() && draft.user.trim());

  return (
    <section className="settings-card" aria-label="Cameras">
      <div className="settings-cardhead">
        <h2 className="settings-label">Cameras</h2>
        <span className={`settings-pill${cameras?.length ? " on" : ""}`}>
          <span className="dot" />
          {cameras === null ? "…" : cameras.length ? `${cameras.length} set up` : "None"}
        </span>
      </div>
      <p className="settings-meta">
        pan/tilt cameras on the home network that jerv can look through and turn. give each one a
        name, its address (an IP like 192.168.1.40) and the login of its web page. the password is
        kept on the box and never shown again.
      </p>
      {cameras?.map((c) =>
        draft?.id === c.id ? null : (
          <div key={c.id} className="settings-switch-row" aria-label={c.name}>
            <span className="settings-meta" style={{ margin: 0 }}>
              <strong>{c.name}</strong> · {c.host} · {c.user}
              {c.has_password ? "" : " · no password"}
            </span>
            <span className="settings-actions" style={{ margin: 0 }}>
              <button
                type="button"
                className="seg"
                disabled={busy}
                onClick={() =>
                  open({ id: c.id, name: c.name, host: c.host, user: c.user, password: "" })
                }
              >
                Edit
              </button>
              {removing === c.id ? (
                <button
                  type="button"
                  className="seg settings-error"
                  disabled={busy}
                  onClick={() => remove(c.id)}
                >
                  Remove {c.name}?
                </button>
              ) : (
                <button
                  type="button"
                  className="seg"
                  disabled={busy}
                  onClick={() => setRemoving(c.id)}
                >
                  Remove
                </button>
              )}
            </span>
          </div>
        ),
      )}
      {draft === null ? (
        <div className="settings-actions">
          <button
            type="button"
            className="seg"
            disabled={cameras === null || busy}
            onClick={() => open({ ...BLANK })}
          >
            Add a camera
          </button>
        </div>
      ) : (
        <div aria-label={draft.id ? "Edit camera" : "New camera"}>
          <label className="settings-field">
            Name
            <input
              value={draft.name}
              placeholder="Porch"
              onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            />
          </label>
          <label className="settings-field">
            Address
            <input
              value={draft.host}
              inputMode="decimal"
              autoComplete="off"
              placeholder="192.168.1.40"
              onChange={(e) => setDraft({ ...draft, host: e.target.value })}
            />
          </label>
          <label className="settings-field">
            User
            <input
              value={draft.user}
              autoComplete="off"
              onChange={(e) => setDraft({ ...draft, user: e.target.value })}
            />
          </label>
          <label className="settings-field">
            Password
            <input
              type="password"
              autoComplete="new-password"
              placeholder={editingSaved?.has_password ? "•••••• (saved)" : ""}
              value={draft.password}
              onChange={(e) => setDraft({ ...draft, password: e.target.value })}
            />
          </label>
          <div className="settings-actions">
            <button type="button" className="seg" disabled={!complete || busy} onClick={saveDraft}>
              {busy ? "Saving…" : "Save"}
            </button>
            <button
              type="button"
              className="seg"
              disabled={!draft.host.trim() || !draft.user.trim() || testing}
              onClick={runTest}
            >
              {testing ? "Testing…" : "Test"}
            </button>
            <button type="button" className="seg" onClick={() => setDraft(null)}>
              Cancel
            </button>
          </div>
          {test && (
            <>
              {test.image && (
                <img
                  className="settings-camera-still"
                  src={test.image}
                  alt="What the camera sees"
                />
              )}
              <p className={`settings-meta${test.ok ? "" : " settings-error"}`}>{test.detail}</p>
            </>
          )}
        </div>
      )}
      {error && <p className="settings-meta settings-error">{error}</p>}
    </section>
  );
}

const EMPTY_TEST: CameraTestResult = {
  ok: false,
  detail: "",
  image: null,
  pan_pct: null,
  tilt_pct: null,
};
