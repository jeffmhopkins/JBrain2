// Device settings → Cameras: the owner's LAN pan/tilt cameras jerv looks through
// (docs/plans/LAN_CAMERAS_PLAN.md). One line per camera opens to its form; Add a camera opens a
// blank one. The box never echoes a password back, so an edit that leaves it blank keeps the
// saved one.

import { type ReactNode, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type CameraInput,
  type CameraSetting,
  type CameraTestResult,
  api,
} from "../api/client";
import { SettingLine, SettingsSub } from "../components/SettingsList";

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

/** The box's cameras, read once: Device settings shows the count on the closed row. */
export function useCameras() {
  const [cameras, setCameras] = useState<CameraSetting[] | null>(null);
  useEffect(() => {
    let live = true;
    void api
      .getCameras()
      .then((list) => {
        if (live) setCameras(list);
      })
      .catch(() => {
        if (live) setCameras([]);
      });
    return () => {
      live = false;
    };
  }, []);
  return { cameras, setCameras };
}

export type Cameras = ReturnType<typeof useCameras>;

export function camerasSummary(cameras: CameraSetting[] | null): string {
  if (cameras === null) return "…";
  return cameras.length ? `${cameras.length} set up` : "None";
}

function CameraForm({
  initial,
  saved,
  busy,
  onSave,
  onRemove,
}: {
  initial: Draft;
  saved: CameraSetting | undefined;
  busy: boolean;
  onSave: (d: Draft) => void;
  onRemove?: () => void;
}): ReactNode {
  const [draft, setDraft] = useState<Draft>(initial);
  const [testing, setTesting] = useState(false);
  const [test, setTest] = useState<CameraTestResult | null>(null);
  const [removing, setRemoving] = useState(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  function runTest() {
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

  const complete = Boolean(draft.name.trim() && draft.host.trim() && draft.user.trim());
  return (
    <div aria-label={draft.id ? "Edit camera" : "New camera"} className="sl-body-fields">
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
          placeholder={saved?.has_password ? "•••••• (saved)" : ""}
          value={draft.password}
          onChange={(e) => setDraft({ ...draft, password: e.target.value })}
        />
      </label>
      <div className="settings-actions">
        <button
          type="button"
          className="seg"
          disabled={!draft.host.trim() || !draft.user.trim() || testing}
          onClick={runTest}
        >
          {testing ? "Testing…" : "Test"}
        </button>
        <button
          type="button"
          className="seg"
          disabled={!complete || busy}
          onClick={() => onSave(draft)}
        >
          {busy ? "Saving…" : "Save"}
        </button>
        {onRemove &&
          (removing ? (
            <button
              type="button"
              className="seg settings-error"
              disabled={busy}
              onClick={() => {
                setRemoving(false);
                onRemove();
              }}
            >
              Remove {saved?.name ?? draft.name}?
            </button>
          ) : (
            <button type="button" className="seg" disabled={busy} onClick={() => setRemoving(true)}>
              Remove
            </button>
          ))}
      </div>
      {test && (
        <>
          {test.image && (
            <img className="settings-camera-still" src={test.image} alt="What the camera sees" />
          )}
          <p className={`settings-meta${test.ok ? "" : " settings-error"}`}>{test.detail}</p>
        </>
      )}
    </div>
  );
}

/** The Cameras category's body. */
export function CameraLines({ c }: { c: Cameras }): ReactNode {
  const { cameras, setCameras } = c;
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // A saved new camera gets its own line, so the Add form starts over blank.
  const [addKey, setAddKey] = useState(0);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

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

  function saveDraft(draft: Draft) {
    if (cameras === null) return;
    const mine = asInput(draft);
    const list = draft.id
      ? cameras.map((cam) => (cam.id === draft.id ? mine : kept(cam)))
      : [...cameras.map(kept), mine];
    save(list, draft.id ? undefined : () => setAddKey((k) => k + 1));
  }

  function remove(id: string) {
    if (cameras === null) return;
    save(cameras.filter((cam) => cam.id !== id).map(kept));
  }

  return (
    <>
      <SettingsSub title="Cameras jerv can look through" />
      {cameras?.map((cam) => (
        <SettingLine
          key={cam.id}
          id={`cam:${cam.id}`}
          title={cam.name}
          value={`${cam.host}${cam.has_password ? "" : " · no password"}`}
          hint="Zones and the rest of motion stay on the camera's own page."
        >
          <CameraForm
            key={`${cam.id}:${cam.name}:${cam.host}:${cam.user}`}
            initial={{ id: cam.id, name: cam.name, host: cam.host, user: cam.user, password: "" }}
            saved={cam}
            busy={busy}
            onSave={saveDraft}
            onRemove={() => remove(cam.id)}
          />
        </SettingLine>
      ))}
      <SettingLine
        id="cam:add"
        title="Add a camera"
        hint="A pan/tilt camera on the home network: its address (an IP like 192.168.1.40) and the login of its web page. The password stays on the box."
      >
        <CameraForm
          key={addKey}
          initial={{ ...BLANK }}
          saved={undefined}
          busy={busy}
          onSave={saveDraft}
        />
      </SettingLine>
      {error && (
        <div className="sl-nest-block">
          <p className="settings-meta settings-error">{error}</p>
        </div>
      )}
    </>
  );
}

const EMPTY_TEST: CameraTestResult = {
  ok: false,
  detail: "",
  image: null,
  pan_pct: null,
  tilt_pct: null,
};
