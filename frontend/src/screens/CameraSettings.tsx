// Device settings → Cameras: the owner's LAN pan/tilt cameras jerv looks through
// (docs/plans/LAN_CAMERAS_PLAN.md). One line per camera opens to its form and its alert basics
// (detection on, how touchy, quiet hours; moved from the camera's motion page, which keeps zones
// and the rest); Add a camera opens a blank one. The box never echoes a password back, so an
// edit that leaves it blank keeps the saved one.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type CameraInput,
  type CameraSetting,
  type CameraTestResult,
  type DetectionSettings,
  api,
} from "../api/client";
import { QUIET_MODES } from "../cameraMotion";
import { PickOne } from "../components/PickOne";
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

/** The box's cameras. Device settings shows the count on the closed row and reads it again as
 *  the category folds. A read that fails says so: it used to land as an empty list, so a box
 *  with cameras read "None" whenever the one read at screen open missed (owner, 2026-12-24). */
export function useCameras() {
  const [cameras, setCameras] = useState<CameraSetting[] | null>(null);
  const [failed, setFailed] = useState(false);
  const live = useRef(true);
  const seq = useRef(0);
  const read = useCallback(() => {
    const n = ++seq.current;
    void api
      .getCameras()
      .then((list) => {
        if (!live.current || n !== seq.current) return;
        setCameras(list);
        setFailed(false);
      })
      .catch(() => {
        if (live.current && n === seq.current) setFailed(true);
      });
  }, []);
  useEffect(() => {
    live.current = true;
    read();
    return () => {
      live.current = false;
    };
  }, [read]);
  return { cameras, setCameras, failed, read };
}

export type Cameras = ReturnType<typeof useCameras>;

export function camerasSummary(cameras: CameraSetting[] | null, failed = false): string {
  // A list read before still stands; only with none is a failed read the whole story.
  if (cameras === null) return failed ? "Couldn't read" : "…";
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
  const { cameras, setCameras, failed, read } = c;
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
      {failed && cameras === null && (
        <div className="sl-nest-block">
          <p className="settings-meta settings-error" role="alert">
            Couldn't read the cameras from the box.{" "}
            <button type="button" className="seg" onClick={read}>
              Try again
            </button>
          </p>
        </div>
      )}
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
          <CameraAlerts cameraId={cam.id} />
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

// --- a camera's alert basics

const DEFAULT_QUIET = { start: "23:00", end: "06:30" };
/** A slider saves once the hand has been still this long, not at every step of a drag. */
const SLIDE_SETTLE_MS = 600;

function errorText(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  return e instanceof Error ? e.message : String(e);
}

/** Detection on, how touchy, and quiet hours: the three a camera's alerts turn on. Saved the
 *  way its motion page saves them: the newest save's answer is shown, a refusal falls back to
 *  what the box last confirmed, and a slider still settling is saved when the line closes. */
export function CameraAlerts({ cameraId }: { cameraId: string }): ReactNode {
  const [settings, setSettings] = useState<DetectionSettings | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const saved = useRef<DetectionSettings | null>(null);
  const shown = useRef<DetectionSettings | null>(null);
  const saveSeq = useRef(0);
  const confirmedSeq = useRef(0);
  const slider = useRef<number | undefined>(undefined);
  const pendingSlide = useRef<number | null>(null);
  const flushRef = useRef<() => void>(() => {});

  const show = useCallback((next: DetectionSettings | null) => {
    shown.current = next;
    setSettings(next);
  }, []);

  async function save(next: DetectionSettings): Promise<boolean> {
    saveSeq.current += 1;
    const n = saveSeq.current;
    show(next);
    setNote(null);
    try {
      const out = await api.saveMotionSettings(cameraId, next);
      if (n > confirmedSeq.current) {
        confirmedSeq.current = n;
        saved.current = out.settings;
      }
      if (n === saveSeq.current) show(out.settings);
      return true;
    } catch (e) {
      if (n === saveSeq.current) {
        show(saved.current);
        setNote(`Couldn't save: ${errorText(e)}`);
      }
      return false;
    }
  }

  function flushSlide() {
    window.clearTimeout(slider.current);
    const pending = pendingSlide.current;
    pendingSlide.current = null;
    if (pending === null || !shown.current) return;
    void save({ ...shown.current, sensitivity: pending });
  }
  flushRef.current = flushSlide;

  useEffect(() => {
    let live = true;
    api
      .motionSettings(cameraId)
      .then((out) => {
        if (!live) return;
        saved.current = out.settings;
        show(out.settings);
      })
      .catch((e) => live && setLoadError(errorText(e)));
    return () => {
      live = false;
      flushRef.current();
      saveSeq.current += 1;
    };
  }, [cameraId, show]);

  function patch(p: Partial<DetectionSettings>) {
    const now = shown.current;
    if (now) void save({ ...now, ...p });
  }

  function slide(sensitivity: number) {
    if (!shown.current) return;
    show({ ...shown.current, sensitivity });
    pendingSlide.current = sensitivity;
    window.clearTimeout(slider.current);
    slider.current = window.setTimeout(flushSlide, SLIDE_SETTLE_MS);
  }

  const s = settings;
  return (
    <section className="sl-body-fields" aria-label="Alerts">
      <span className="sl-nsec" style={{ margin: 0 }}>
        Alerts
      </span>
      {loadError ? (
        <p className="settings-meta settings-error">
          Couldn&apos;t read the detection settings: {loadError}
        </p>
      ) : !s ? (
        <p className="settings-meta">Loading…</p>
      ) : (
        <>
          <div className="settings-switch-row">
            <span className="settings-meta" style={{ margin: 0 }}>
              Detection
            </span>
            <button
              type="button"
              role="switch"
              aria-label="Detection"
              aria-checked={s.enabled}
              className={`settings-switch${s.enabled ? " on" : ""}`}
              onClick={() => patch({ enabled: !s.enabled })}
            >
              <span className="knob" />
            </button>
          </div>
          <label className="settings-field">
            How touchy
            <input
              type="range"
              min={0}
              max={100}
              step={5}
              value={s.sensitivity}
              aria-label="Sensitivity"
              onChange={(e) => slide(Number(e.target.value))}
            />
          </label>
          <p className="sl-hint">
            Low ignores small or unsure things (leaves, headlights); high takes nearly anything.
          </p>
          <div className="settings-switch-row">
            <span className="settings-meta" style={{ margin: 0 }}>
              Quiet hours
            </span>
            <button
              type="button"
              role="switch"
              aria-label="Quiet hours"
              aria-checked={s.quiet_hours !== null}
              className={`settings-switch${s.quiet_hours ? " on" : ""}`}
              onClick={() => patch({ quiet_hours: s.quiet_hours ? null : DEFAULT_QUIET })}
            >
              <span className="knob" />
            </button>
          </div>
          {s.quiet_hours && (
            <>
              <div className="sl-times">
                <input
                  type="time"
                  aria-label="Quiet from"
                  value={s.quiet_hours.start}
                  onChange={(e) =>
                    e.target.value &&
                    patch({
                      quiet_hours: { ...(s.quiet_hours ?? DEFAULT_QUIET), start: e.target.value },
                    })
                  }
                />
                <span className="settings-meta">to</span>
                <input
                  type="time"
                  aria-label="Quiet until"
                  value={s.quiet_hours.end}
                  onChange={(e) =>
                    e.target.value &&
                    patch({
                      quiet_hours: { ...(s.quiet_hours ?? DEFAULT_QUIET), end: e.target.value },
                    })
                  }
                />
              </div>
              <PickOne
                label="During quiet hours"
                value={s.quiet_mode}
                options={QUIET_MODES.map((q) => ({ key: q.mode, label: q.label }))}
                onPick={(m) => patch({ quiet_mode: m })}
              />
            </>
          )}
          {note && <p className="settings-meta settings-error">{note}</p>}
        </>
      )}
    </section>
  );
}
