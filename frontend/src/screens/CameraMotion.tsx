// Motion on the camera wall (docs/plans/LAN_CAMERAS_PLAN.md W3c; mocks
// docs/mocks/camera-screens/motion-*.html, drawn over direction B and fitted to the wall): a
// camera's detection settings page, the zone editor and each zone's rules, motion rows in
// Activity, the Dropped sheet, and the event a motion notification opens. Every setting is in
// the PWA: nothing here needs the box's terminal.
//
// The pages sit inside the Cameras screen (a back chevron and the back gesture return to the
// wall or Activity), the rules and choices are Sheets over them, and the API is W3b's
// (api/camera_motion.py). What the mocks show that the API can't do yet is left out, not faked.

import { type PointerEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  type CameraStatus,
  type CameraView,
  type CameraZone,
  type CameraZones,
  type CastTv,
  type DetectionSettings,
  type FollowClass,
  type FollowRule,
  type FollowStatus,
  type IgnoreRule,
  type MotionEvent,
  type MotionWebhookToken,
  type ObjectClass,
  type PackageRule,
  type PackageVisit,
  type WatchRule,
  type ZoneKind,
  api,
  generatedImageThumbUrl,
  generatedImageUrl,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import {
  ACTIONS,
  CAP_CHOICES,
  CLASSES,
  CLASS_LABEL,
  CLASS_PLURAL,
  DEFAULT_FOLLOW,
  DWELL_CHOICES,
  FOLLOW_CLASSES,
  FOLLOW_FOR_CHOICES,
  FOLLOW_LOST_CHOICES,
  FOLLOW_PACE_CHOICES,
  GONE_CHOICES,
  MAX_ZONE_NAME,
  MAX_ZONE_POINTS,
  type Pt,
  QUIET_MODES,
  REPEAT_CHOICES,
  RETENTION_CHOICES,
  RETURN_CHOICES,
  SOUND_CLASSES,
  STILL_OUT_CHOICES,
  type TodayCounts,
  boxFrom,
  boxLabel,
  classLabel,
  closesAt,
  detectorLine,
  dropReasons,
  dropSummary,
  eventTitle,
  followLine,
  footOf,
  hasArea,
  lookingFor,
  outcomeTag,
  packageState,
  pctOf,
  seconds,
  svgPoints,
  timeSpan,
  todayCounts,
  todayIn,
  watchRule,
  whoHears,
  zoneAround,
  zoneCounts,
  zoneSummary,
} from "../cameraMotion";
import { clock, dayLabel } from "../cameras";
import { PickOne, type PickOption } from "../components/PickOne";
import { Sheet } from "../components/Sheet";
import {
  BotIcon,
  CastIcon,
  CheckIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  CopyIcon,
  EyeIcon,
  EyeOffIcon,
  LockIcon,
  MessageIcon,
  MoveIcon,
  PencilIcon,
  SmartphoneIcon,
  TrashIcon,
  UndoIcon,
} from "../components/icons";

function errorText(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  return e instanceof Error ? e.message : String(e);
}

/** A page inside the Cameras screen: its own header, and back closes it first. */
export function Page({
  title,
  onBack,
  action,
  children,
}: {
  title: string;
  onBack: () => void;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  useBackLayer(onBack);
  return (
    <>
      <div className="mo-head">
        <button type="button" className="cam-ibtn" aria-label="Back a page" onClick={onBack}>
          <ChevronLeftIcon size={22} />
        </button>
        <h2 className="mo-title">{title}</h2>
        {action}
      </div>
      {children}
    </>
  );
}

export function Switch({
  on,
  label,
  disabled,
  onChange,
}: {
  on: boolean;
  label: string;
  disabled?: boolean;
  onChange: (on: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      className="mo-switch"
      disabled={disabled}
      onClick={() => onChange(!on)}
    >
      <i />
    </button>
  );
}

/** A pick-one row over any value: PickOne keys are strings, so each value goes by its own. */
function Choices<T extends string | number | null>({
  label,
  value,
  options,
  word,
  disabled,
  onPick,
}: {
  label: string;
  value: T;
  options: readonly T[];
  word: (v: T) => string;
  disabled?: boolean;
  onPick: (v: T) => void;
}) {
  return (
    <PickOne
      label={label}
      className="cam-pick"
      options={options.map((o) => ({ key: String(o), label: word(o), disabled: !!disabled }))}
      value={String(value)}
      onPick={(k) => {
        const o = options.find((x) => String(x) === k);
        if (o !== undefined) onPick(o);
      }}
    />
  );
}

function ClassChips<C extends ObjectClass>({
  picked,
  onToggle,
  label,
  options = CLASSES as readonly C[],
}: {
  picked: readonly C[];
  onToggle: (c: C) => void;
  label: string;
  options?: readonly C[];
}) {
  return (
    <fieldset className="cam-chips wrap mo-fieldset" aria-label={label}>
      {options.map((c) => {
        const on = picked.includes(c);
        return (
          <button
            key={c}
            type="button"
            className={`cam-chip${on ? " on" : ""}`}
            aria-pressed={on}
            onClick={() => onToggle(c)}
          >
            {on && <CheckIcon size={14} />}
            {CLASS_LABEL[c]}
          </button>
        );
      })}
    </fieldset>
  );
}

const IGNORE_PICK: PickOption<"all" | "some">[] = [
  { key: "all", label: "Everything" },
  { key: "some", label: "Only some things" },
];

function toggled<T>(list: readonly T[], item: T): T[] {
  return list.includes(item) ? list.filter((x) => x !== item) : [...list, item];
}

// --- the picture with zones, dots and a box drawn over it

/** The frame's shape, taken from the still once it loads. Zones, boxes and taps are percent
 *  of the picture, so the frame must be the picture: a 4:3 or portrait still in the 16:9
 *  default would be cropped and every tap would land off its spot. */
function useStillShape(): [React.CSSProperties | undefined, (e: React.SyntheticEvent) => void] {
  const [ratio, setRatio] = useState<string | null>(null);
  const onLoad = useCallback((e: React.SyntheticEvent) => {
    const img = e.currentTarget as HTMLImageElement;
    if (img.naturalWidth && img.naturalHeight)
      setRatio(`${img.naturalWidth} / ${img.naturalHeight}`);
  }, []);
  return [ratio ? { aspectRatio: ratio } : undefined, onLoad];
}

function ZoneShapes({ zones, highlight }: { zones: readonly CameraZone[]; highlight?: string }) {
  return (
    <>
      {zones.map((z) => (
        <polygon
          key={z.id}
          points={svgPoints(z.points)}
          className={`mo-zone ${z.kind}${highlight === z.id ? " hi" : ""}`}
          vectorEffect="non-scaling-stroke"
        />
      ))}
    </>
  );
}

function Hatch() {
  return (
    <defs>
      <pattern
        id="mo-hatch"
        width="3"
        height="3"
        patternUnits="userSpaceOnUse"
        patternTransform="rotate(45)"
      >
        <rect width="1.2" height="3" className="mo-hatch-line" />
      </pattern>
    </defs>
  );
}

/** Zone names on the picture, at each zone's top-left corner. */
function ZoneNames({ zones }: { zones: readonly CameraZone[] }) {
  return (
    <>
      {zones.map((z) => {
        const x = Math.min(...z.points.map((p) => p[0]));
        const y = Math.min(...z.points.map((p) => p[1]));
        return (
          <span
            key={z.id}
            className={`mo-zone-name ${z.kind}`}
            style={{ left: `${Math.min(x, 80)}%`, top: `${Math.min(y, 90)}%` }}
          >
            {z.kind === "ignore" && <EyeOffIcon size={11} />}
            {z.name}
          </span>
        );
      })}
    </>
  );
}

// --- the detection settings page

const DEFAULT_QUIET = { start: "23:00", end: "06:30" };

export function DetectionPage({
  camera,
  onBack,
  onZones,
  onNotice,
  onSettings,
}: {
  camera: CameraStatus;
  onBack: () => void;
  onZones: () => void;
  onNotice: (words: string) => void;
  /** The saved settings, so the wall's card agrees without reading them again. */
  onSettings: (s: DetectionSettings) => void;
}) {
  const [settings, setSettings] = useState<DetectionSettings | null>(null);
  const [hasHook, setHasHook] = useState(false);
  const [detectorReady, setDetectorReady] = useState<boolean | null>(null);
  const [streamReady, setStreamReady] = useState<boolean | undefined>(undefined);
  const [follow, setFollow] = useState<FollowStatus | null | undefined>(undefined);
  const [views, setViews] = useState<CameraView[]>([]);
  const [doorZones, setDoorZones] = useState<CameraZone[]>([]);
  const [zones, setZones] = useState<CameraZone[] | null>(null);
  const [today, setToday] = useState<TodayCounts | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [token, setToken] = useState<MotionWebhookToken | null>(null);
  const [arming, setArming] = useState<"clear" | "hook" | "unhook" | null>(null);
  const [busy, setBusy] = useState(false);
  // What the box last confirmed, what is shown now (read by the slider's timer and by saves,
  // which may fire after the render that set them), and the numbers that order the saves:
  // only the newest one's answer is shown, and the newest success is the confirmed state.
  const saved = useRef<DetectionSettings | null>(null);
  const shown = useRef<DetectionSettings | null>(null);
  const saveSeq = useRef(0);
  const confirmedSeq = useRef(0);
  const slider = useRef<number | undefined>(undefined);
  const pendingSlide = useRef<{ camera: string; sensitivity: number } | null>(null);
  const flushSlideRef = useRef<() => void>(() => {});
  const id = camera.id;

  const show = useCallback((next: DetectionSettings | null) => {
    shown.current = next;
    setSettings(next);
  }, []);

  useEffect(() => {
    let live = true;
    show(null);
    saved.current = null;
    api
      .motionSettings(id)
      .then((out) => {
        if (!live) return;
        show(out.settings);
        saved.current = out.settings;
        setHasHook(out.has_webhook);
        setDetectorReady(out.detector_ready);
        setStreamReady(out.stream_ready);
        setFollow(out.follow);
      })
      .catch((e) => live && setLoadError(errorText(e)));
    api
      .cameraViews(id)
      .then((v) => live && setViews(v))
      .catch(() => {});
    api
      .cameraZones(id)
      .then((z) => live && setZones(z.zones))
      .catch(() => live && setZones([]));
    api
      .motionCounts({ cameraId: id, days: 1 })
      .then((c) => live && setToday(todayCounts(c)))
      .catch(() => {});
    return () => {
      live = false;
      // A slider still settling is saved, not lost, when the page closes or the camera
      // changes; anything still in flight for this camera is no longer shown.
      flushSlideRef.current();
      saveSeq.current += 1;
    };
  }, [id, show]);

  /** Saves `next` and says whether the box took it. A later save's answer wins over an
   *  earlier one's, and a refusal falls back to what the box last confirmed. */
  async function save(next: DetectionSettings, cam: string = id): Promise<boolean> {
    saveSeq.current += 1;
    const n = saveSeq.current;
    show(next);
    try {
      const out = await api.saveMotionSettings(cam, next);
      if (n > confirmedSeq.current) {
        confirmedSeq.current = n;
        saved.current = out.settings;
      }
      if (n === saveSeq.current) {
        show(out.settings);
        onSettings(out.settings);
        setDetectorReady(out.detector_ready);
        setStreamReady(out.stream_ready);
        setFollow(out.follow);
      }
      return true;
    } catch (e) {
      if (n === saveSeq.current) {
        show(saved.current);
        onNotice(`Couldn't save: ${errorText(e)}`);
      }
      return false;
    }
  }

  /** A change on top of what is shown now; a function reads that, so two quick taps
   *  each build on the other rather than on the render they were drawn from. */
  function patch(
    p: Partial<DetectionSettings> | ((now: DetectionSettings) => Partial<DetectionSettings>),
  ) {
    const now = shown.current;
    if (now) void save({ ...now, ...(typeof p === "function" ? p(now) : p) });
  }

  function patchPackages(p: Partial<PackageRule>) {
    if (shown.current) patch({ packages: { ...shown.current.packages, ...p } });
  }

  function patchFollow(p: Partial<FollowRule>) {
    if (shown.current) patch({ follow: { ...(shown.current.follow ?? DEFAULT_FOLLOW), ...p } });
  }

  // The door area is drawn on the door view: the watch view's zones are already here, and
  // another view's are read when it is picked.
  const doorViewId = settings?.packages.view_id ?? null;
  useEffect(() => {
    let live = true;
    if (doorViewId === null) {
      setDoorZones([]);
      return;
    }
    api
      .cameraZones(id, doorViewId)
      .then((z) => live && setDoorZones(z.zones))
      .catch(() => live && setDoorZones([]));
    return () => {
      live = false;
    };
  }, [id, doorViewId]);

  // The slider saves once it settles, not on every step of a drag, and then only its own
  // value on top of whatever is shown by then: other changes may have landed meanwhile.
  function flushSlide() {
    window.clearTimeout(slider.current);
    const pending = pendingSlide.current;
    pendingSlide.current = null;
    if (!pending || !shown.current) return;
    void save({ ...shown.current, sensitivity: pending.sensitivity }, pending.camera);
  }
  flushSlideRef.current = flushSlide;

  function slide(sensitivity: number) {
    if (!shown.current) return;
    show({ ...shown.current, sensitivity });
    pendingSlide.current = { camera: id, sensitivity };
    window.clearTimeout(slider.current);
    slider.current = window.setTimeout(flushSlide, 600);
  }

  async function mint() {
    setBusy(true);
    try {
      setToken(await api.mintMotionWebhook(id));
      setHasHook(true);
      setArming(null);
    } catch (e) {
      onNotice(`Couldn't make a token: ${errorText(e)}`);
    } finally {
      setBusy(false);
    }
  }

  async function clearHook() {
    setBusy(true);
    try {
      await api.clearMotionWebhook(id);
      setHasHook(false);
      setToken(null);
      setArming(null);
      onNotice("The camera's alarm token is cleared");
    } catch (e) {
      onNotice(`Couldn't clear it: ${errorText(e)}`);
    } finally {
      setBusy(false);
    }
  }

  async function offAndClear() {
    if (!shown.current) return;
    setBusy(true);
    try {
      // Today's events are kept unless detection is really off: save says why it isn't.
      if (!(await save({ ...shown.current, enabled: false }))) return;
      const n = await api.clearMotionToday(id);
      setToday({ motion: 0, dropped: 0, logged: 0, notify: 0, woke: 0 });
      onNotice(`Detection off · cleared ${n} event${n === 1 ? "" : "s"} from today`);
    } catch (e) {
      onNotice(`Couldn't clear today: ${errorText(e)}`);
    } finally {
      setBusy(false);
      setArming(null);
    }
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      onNotice("Copied");
    } catch {
      onNotice("Couldn't copy: select it and copy by hand");
    }
  }

  const s = settings;
  const areaZones = (doorViewId === null ? (zones ?? []) : doorZones).filter(
    (z) => z.kind === "watch" || z.id === s?.packages.zone_id,
  );
  const looking = lookingFor(zones ?? []);
  const hears = whoHears(zones ?? []);
  return (
    <Page title={`${camera.name} · Detection`} onBack={onBack}>
      {loadError ? (
        <div className="cam-banner bad">
          <div className="cam-banner-t">Couldn't read the detection settings</div>
          <p>{loadError}</p>
        </div>
      ) : !s ? (
        <p className="cam-empty">Loading…</p>
      ) : (
        <>
          <section className="cam-card mo-list">
            <div className="mo-row">
              <span className="cam-grow">
                <span className="mo-row-t">Detection</span>
                <span className="mo-row-s">Runs on the box. Nothing leaves the house.</span>
              </span>
              <Switch on={s.enabled} label="Detection" onChange={(on) => patch({ enabled: on })} />
            </div>
            {today && (
              <div className="mo-row mo-note-row">
                <span className="mo-row-s">
                  {today.motion} motion today · {today.dropped} dropped · {today.woke} woke jerv
                </span>
              </div>
            )}
          </section>

          <h3 className="cam-sec">Where</h3>
          <section className="cam-card mo-list">
            <div className="mo-row">
              <span className="cam-grow">
                <span className="mo-row-t">Watch view</span>
                <span className="mo-row-s">
                  {camera.watch_view
                    ? `Zones live here; ${camera.name} parks here`
                    : "Mark one in Aim → Saved views → Edit"}
                </span>
              </span>
              <span className="mo-val">{camera.watch_view ?? "None"}</span>
            </div>
            <div className="mo-row mo-col">
              <span className="mo-row-t">Go back after aiming</span>
              <Choices
                label="Go back after aiming"
                value={s.return_after_s}
                options={RETURN_CHOICES}
                word={seconds}
                onPick={(v) => patch({ return_after_s: v })}
              />
            </div>
            <button type="button" className="mo-row" onClick={onZones}>
              <span className="cam-grow">
                <span className="mo-row-t">Zones</span>
                <span className="mo-row-s">{zones === null ? "…" : zoneCounts(zones)}</span>
              </span>
              <span className="mo-val">Edit</span>
              <ChevronRightIcon size={18} />
            </button>
          </section>

          <h3 className="cam-sec">How touchy</h3>
          <section className="cam-card mo-pad">
            <div className="mo-slider">
              <span className="cam-faint">Low</span>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                value={s.sensitivity}
                aria-label="Sensitivity"
                onChange={(e) => slide(Number(e.target.value))}
              />
              <span className="cam-faint">High</span>
            </div>
            <p className="mo-help">
              Low ignores small or unsure things (leaves, headlights); high takes nearly anything.
              {today ? ` ${today.motion} motion today at this setting.` : ""}
            </p>
          </section>

          <h3 className="cam-sec">Look for</h3>
          <button type="button" className="cam-card mo-row mo-card-row" onClick={onZones}>
            <span className="cam-grow">
              <span className="mo-row-t">
                {looking.length ? looking.map(classLabel).join(", ") : "Nothing yet"}
              </span>
              <span className="mo-row-s">Each watch zone picks what it alerts on</span>
            </span>
            <ChevronRightIcon size={18} />
          </button>

          <h3 className="cam-sec">What sees it</h3>
          <section className="cam-card mo-list">
            <div className="mo-row">
              <span className="cam-grow">
                <span className="mo-row-t">Object model</span>
                <span
                  className={`mo-row-s${s.detector && detectorReady === false ? " cam-warn" : ""}`}
                >
                  {detectorLine(s.detector, detectorReady)}
                </span>
              </span>
              <Switch
                on={s.detector}
                label="Object model"
                onChange={(on) => patch({ detector: on })}
              />
            </div>
          </section>

          <FollowSection
            rule={s.follow ?? DEFAULT_FOLLOW}
            status={follow}
            detector={s.detector}
            savedViews={views.length}
            onPatch={patchFollow}
          />

          <h3 className="cam-sec">Packages at the door</h3>
          <section className="cam-card mo-list">
            <div className="mo-row">
              <span className="cam-grow">
                <span className="mo-row-t">Package alerts</span>
                <span className="mo-row-s">
                  Someone leaves something and goes: jerv checks the stills from before and after,
                  and you get one line, <em>Package left at {camera.name}</em>.
                </span>
              </span>
              <Switch
                on={s.packages.enabled}
                label="Package alerts"
                onChange={(on) => patchPackages({ enabled: on })}
              />
            </div>
            {s.packages.enabled && (
              <>
                {!s.detector && (
                  <div className="mo-row mo-note-row">
                    <span className="mo-row-s cam-warn">
                      Needs the object model on: it is how the box knows someone came and went.
                    </span>
                  </div>
                )}
                {streamReady === false && (
                  <div className="mo-row mo-note-row">
                    <span className="mo-row-s cam-warn">
                      Needs the box to read the camera&apos;s stream (the camaudio relay), which
                      this box doesn&apos;t have: the still from before a visit comes only from it,
                      so no visit is checked. The camera&apos;s own alarm can&apos;t stand in.
                    </span>
                  </div>
                )}
                <div className="mo-row mo-col">
                  <span className="mo-row-t">
                    Door view{" "}
                    <span className="mo-row-s">
                      a pan/tilt camera checks only here, and while a visit is open there it waits
                      there instead of going back to the watch view
                    </span>
                  </span>
                  <Choices
                    label="Door view"
                    value={s.packages.view_id}
                    options={[null, ...views.filter((v) => !v.is_watch).map((v) => v.id)]}
                    word={(v) =>
                      v === null
                        ? `Watch view${camera.watch_view ? ` (${camera.watch_view})` : ""}`
                        : (views.find((x) => x.id === v)?.name ?? "Gone")
                    }
                    onPick={(v) => patchPackages({ view_id: v, zone_id: null })}
                  />
                </div>
                <div className="mo-row mo-col">
                  <span className="mo-row-t">Door area</span>
                  <Choices
                    label="Door area"
                    value={s.packages.zone_id}
                    options={[null, ...areaZones.map((z) => z.id)]}
                    word={(v) =>
                      v === null
                        ? areaZones.length
                          ? "All watch zones"
                          : "The whole picture"
                        : (areaZones.find((z) => z.id === v)?.name ?? "Gone")
                    }
                    onPick={(v) => patchPackages({ zone_id: v })}
                  />
                </div>
                <div className="mo-row mo-col">
                  <span className="mo-row-t">
                    Gone after <span className="mo-row-s">nobody seen at the door for</span>
                  </span>
                  <Choices
                    label="Gone after"
                    value={s.packages.gone_after_s}
                    options={withValue(GONE_CHOICES, s.packages.gone_after_s)}
                    word={seconds}
                    onPick={(v) => patchPackages({ gone_after_s: v })}
                  />
                </div>
                <div className="mo-row mo-col">
                  <span className="mo-row-t">Still there after</span>
                  <Choices
                    label="Still there after"
                    value={s.packages.still_out_after_h}
                    options={
                      STILL_OUT_CHOICES.includes(
                        s.packages.still_out_after_h as (typeof STILL_OUT_CHOICES)[number],
                      )
                        ? [...STILL_OUT_CHOICES]
                        : [...STILL_OUT_CHOICES, s.packages.still_out_after_h]
                    }
                    word={(v) => (v === null ? "Don't tell" : `${v} h`)}
                    onPick={(v) => patchPackages({ still_out_after_h: v })}
                  />
                </div>
                <div className="mo-row">
                  <span className="cam-grow">
                    <span className="mo-row-t">Tell me when it's taken</span>
                    <span className="mo-row-s">checked every 10 minutes for a day</span>
                  </span>
                  <Switch
                    on={s.packages.tell_taken}
                    label="Tell me when it's taken"
                    onChange={(on) => patchPackages({ tell_taken: on })}
                  />
                </div>
              </>
            )}
          </section>

          <h3 className="cam-sec">Quiet hours</h3>
          <section className="cam-card mo-list">
            <div className="mo-row">
              <span className="cam-grow mo-hours">
                {s.quiet_hours ? (
                  <>
                    <input
                      type="time"
                      className="cam-input mo-time"
                      aria-label="Quiet from"
                      value={s.quiet_hours.start}
                      onChange={(e) =>
                        e.target.value &&
                        patch({
                          quiet_hours: {
                            ...(s.quiet_hours ?? DEFAULT_QUIET),
                            start: e.target.value,
                          },
                        })
                      }
                    />
                    <span className="cam-faint">to</span>
                    <input
                      type="time"
                      className="cam-input mo-time"
                      aria-label="Quiet until"
                      value={s.quiet_hours.end}
                      onChange={(e) =>
                        e.target.value &&
                        patch({
                          quiet_hours: { ...(s.quiet_hours ?? DEFAULT_QUIET), end: e.target.value },
                        })
                      }
                    />
                  </>
                ) : (
                  <span className="mo-row-t">None</span>
                )}
              </span>
              <Switch
                on={s.quiet_hours !== null}
                label="Quiet hours"
                onChange={(on) => patch({ quiet_hours: on ? DEFAULT_QUIET : null })}
              />
            </div>
            {s.quiet_hours && (
              <div className="mo-row mo-col">
                <span className="mo-row-t">During them</span>
                <Choices
                  label="During quiet hours"
                  value={s.quiet_mode}
                  options={QUIET_MODES.map((q) => q.mode)}
                  word={(m) => QUIET_MODES.find((q) => q.mode === m)?.label ?? m}
                  onPick={(m) => patch({ quiet_mode: m })}
                />
              </div>
            )}
          </section>

          <h3 className="cam-sec">Who hears about it</h3>
          <section className="cam-card mo-list">
            <button type="button" className="mo-row" onClick={onZones}>
              <span className="mo-ico violet">
                <BotIcon size={20} />
              </span>
              <span className="cam-grow">
                <span className="mo-row-t">jerv</span>
                <span className="mo-row-s">
                  {hears.wake_jerv
                    ? `Woken by ${plural(hears.wake_jerv, "zone")}; gets the still, decides who to tell`
                    : "No zone wakes jerv"}
                </span>
              </span>
              <ChevronRightIcon size={18} />
            </button>
            <button type="button" className="mo-row" onClick={onZones}>
              <span className="mo-ico">
                <SmartphoneIcon size={20} />
              </span>
              <span className="cam-grow">
                <span className="mo-row-t">Your phone</span>
                <span className="mo-row-s">
                  {hears.notify
                    ? `Straight away from ${plural(hears.notify, "zone")}, and when jerv says so`
                    : "When jerv says so"}
                </span>
              </span>
              <ChevronRightIcon size={18} />
            </button>
          </section>

          <DoorCast settings={s} onPatch={patch} />

          <h3 className="cam-sec">Limits</h3>
          <section className="cam-card mo-list">
            <div className="mo-row mo-col">
              <span className="mo-row-t">
                Same zone again <span className="mo-row-s">no repeat alert within</span>
              </span>
              <Choices
                label="Same zone again"
                value={s.repeat_s}
                options={REPEAT_CHOICES}
                word={(v) => (v === 0 ? "No limit" : seconds(v))}
                onPick={(v) => patch({ repeat_s: v })}
              />
            </div>
            <div className="mo-row mo-col">
              <span className="mo-row-t">
                Wake jerv at most{" "}
                <span className="mo-row-s">
                  a day, then just log until midnight
                  {today ? ` · ${today.woke} today` : ""}
                </span>
              </span>
              <Choices
                label="Wake jerv at most"
                value={s.daily_wake_cap}
                options={withValue(CAP_CHOICES, s.daily_wake_cap)}
                word={String}
                onPick={(v) => patch({ daily_wake_cap: v })}
              />
            </div>
            <div className="mo-row mo-col">
              <span className="mo-row-t">Keep events</span>
              <Choices
                label="Keep events"
                value={s.retention_days}
                options={withValue(RETENTION_CHOICES, s.retention_days)}
                word={(v) => `${v} days`}
                onPick={(v) => patch({ retention_days: v })}
              />
            </div>
            <div className="mo-row">
              <span className="cam-grow">
                <span className="mo-row-t">Keep stills of dropped motion</span>
                <span className="mo-row-s">one day, for checking misses</span>
              </span>
              <Switch
                on={s.keep_dropped_stills}
                label="Keep stills of dropped motion"
                onChange={(on) => patch({ keep_dropped_stills: on })}
              />
            </div>
          </section>

          <h3 className="cam-sec">The camera's own motion alarm</h3>
          <section className="cam-card mo-list">
            <div className="mo-row">
              <span className="mo-ico">
                <LockIcon size={20} />
              </span>
              <span className="cam-grow">
                <span className="mo-row-t">{hasHook ? "Token set" : "No token"}</span>
                <span className="mo-row-s">
                  The camera tells the box when something moves. It sends this token, and is heard
                  only from its own address on the house network.
                </span>
              </span>
            </div>
            {token && (
              <div className="mo-row mo-col mo-token">
                <span className="cam-warn mo-row-s">Shown this once. Copy it into the camera.</span>
                <div className="mo-token-box">
                  <code className="cam-mono">{token.token}</code>
                  <button
                    type="button"
                    className="cam-ibtn"
                    aria-label="Copy the token"
                    onClick={() => void copy(token.token)}
                  >
                    <CopyIcon size={18} />
                  </button>
                </div>
                <span className="mo-row-s">
                  POST <span className="cam-mono">{token.path}</span> with the header{" "}
                  <span className="cam-mono">Authorization: Bearer …</span>
                </span>
              </div>
            )}
            <div className="mo-row mo-btns">
              <button
                type="button"
                className="cam-btn"
                disabled={busy}
                onClick={() => (hasHook && arming !== "hook" ? setArming("hook") : void mint())}
              >
                {hasHook
                  ? arming === "hook"
                    ? "Tap again: the old one stops"
                    : "New token"
                  : "Make a token"}
              </button>
              {hasHook && (
                <button
                  type="button"
                  className={`cam-btn ghost${arming === "unhook" ? " mo-danger armed" : ""}`}
                  disabled={busy}
                  onClick={() => (arming === "unhook" ? void clearHook() : setArming("unhook"))}
                >
                  {arming === "unhook" ? "Tap again: the camera's alarm stops" : "Clear"}
                </button>
              )}
            </div>
          </section>

          <button
            type="button"
            className={`cam-btn block mo-danger${arming === "clear" ? " armed" : ""}`}
            disabled={busy}
            onClick={() => (arming === "clear" ? void offAndClear() : setArming("clear"))}
          >
            {arming === "clear"
              ? "Tap again to turn off and clear"
              : "Turn off and clear today's events"}
          </button>
        </>
      )}
    </Page>
  );
}

/** A pan/tilt camera following what it sees from its watch view, then going back
 *  (LAN_CAMERAS_PLAN.md W3h). The motor pace and the field of view stay the box's defaults
 *  until the cameras are measured; only what the owner would choose is here. */
function FollowSection({
  rule,
  status,
  detector,
  savedViews,
  onPatch,
}: {
  rule: FollowRule;
  status: FollowStatus | null | undefined;
  detector: boolean;
  savedViews: number;
  onPatch: (p: Partial<FollowRule>) => void;
}) {
  const slowed = status?.mode === "views" && rule.mode === "smooth";
  return (
    <>
      <h3 className="cam-sec">Follow</h3>
      <section className="cam-card mo-list">
        <div className="mo-row">
          <span className="cam-grow">
            <span className="mo-row-t">Follow what it sees</span>
            <span className={`mo-row-s${rule.enabled && (!detector || slowed) ? " cam-warn" : ""}`}>
              {followLine(rule, status, detector)}
            </span>
          </span>
          <Switch
            on={rule.enabled}
            label="Follow what it sees"
            onChange={(on) => onPatch({ enabled: on })}
          />
        </div>
        {rule.enabled && (
          <>
            <div className="mo-row mo-col">
              <span className="mo-row-t">Follow</span>
              <ClassChips<FollowClass>
                label="Follow"
                options={FOLLOW_CLASSES}
                picked={rule.classes}
                onToggle={(c) => {
                  const next = toggled(rule.classes, c);
                  if (next.length) onPatch({ classes: next });
                }}
              />
            </div>
            <div className="mo-row mo-col">
              <span className="mo-row-t">
                How it moves{" "}
                <span className="mo-row-s">
                  {rule.mode === "views"
                    ? savedViews >= 2
                      ? "jumps to the saved view nearest them"
                      : "needs a saved view or two besides the watch view"
                    : "small turns keep them in the middle"}
                </span>
              </span>
              <Choices
                label="How it moves"
                value={rule.mode}
                options={["smooth", "views"] as const}
                word={(m) => (m === "smooth" ? "Smoothly" : "By saved views")}
                onPick={(m) => onPatch({ mode: m })}
              />
            </div>
            <div className="mo-row mo-col">
              <span className="mo-row-t">Follow for at most</span>
              <Choices
                label="Follow for at most"
                value={rule.max_follow_s}
                options={withValue(FOLLOW_FOR_CHOICES, rule.max_follow_s)}
                word={seconds}
                onPick={(v) => onPatch({ max_follow_s: v })}
              />
            </div>
            <div className="mo-row mo-col">
              <span className="mo-row-t">
                Back home <span className="mo-row-s">once they're out of sight for</span>
              </span>
              <Choices
                label="Back home after"
                value={rule.return_after_s}
                options={withValue(FOLLOW_LOST_CHOICES, rule.return_after_s)}
                word={seconds}
                onPick={(v) => onPatch({ return_after_s: v })}
              />
            </div>
            <div className="mo-row mo-col">
              <span className="mo-row-t">
                Turn at most <span className="mo-row-s">once every</span>
              </span>
              <Choices
                label="Turn at most once every"
                value={rule.move_every_s}
                options={withValue(FOLLOW_PACE_CHOICES, rule.move_every_s)}
                word={(v) => `${v} s`}
                onPick={(v) => onPatch({ move_every_s: v })}
              />
            </div>
            <div className="mo-row mo-note-row">
              <span className="mo-row-s">
                Starts only from the watch view. While it follows, the watch view&apos;s zones are
                paused; you or jerv aiming it stops it, and with a package visit open it ends at the
                door view.
              </span>
            </div>
          </>
        )}
      </section>
    </>
  );
}

/** A person at the door goes live on the TVs picked here, with no card: the switch is the
 *  owner's standing okay (LAN_CAMERAS_PLAN.md W3e; mock camera-screens/live-cast.html, 4). */
function DoorCast({
  settings: s,
  onPatch,
}: {
  settings: DetectionSettings;
  onPatch: (
    p: Partial<DetectionSettings> | ((now: DetectionSettings) => Partial<DetectionSettings>),
  ) => void;
}) {
  const [tvs, setTvs] = useState<CastTv[] | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  useEffect(() => {
    let live = true;
    api
      .castTvs()
      .then((out) => live && setTvs(out.tvs))
      .catch(() => {
        if (!live) return;
        setTvs([]);
        setUnreachable(true);
      });
    return () => {
      live = false;
    };
  }, []);
  const picked = new Set(s.cast_tvs);
  // A TV picked before that the finder can't see now stays listed, so it can be unpicked.
  const rows = [
    ...(tvs ?? []).map((t) => ({ id: t.id, name: t.name, away: false })),
    ...s.cast_tvs
      .filter((id) => tvs !== null && !tvs.some((t) => t.id === id))
      .map((id) => ({
        id,
        name: unreachable ? "A TV picked before" : "A TV not on the network",
        away: true,
      })),
  ];
  function toggle(id: string) {
    onPatch((now) => ({
      cast_tvs: now.cast_tvs.includes(id)
        ? now.cast_tvs.filter((t) => t !== id)
        : [...now.cast_tvs, id],
    }));
  }
  return (
    <>
      <h3 className="cam-sec">Put it on a TV</h3>
      <section className="cam-card mo-list">
        <div className="mo-row">
          <span className="mo-ico">
            <CastIcon size={20} />
          </span>
          <span className="cam-grow">
            <span className="mo-row-t">Cast live when someone's at the door</span>
            <span className="mo-row-s">
              A person in a watch zone. No card: this switch is your okay.
            </span>
          </span>
          <Switch
            on={s.cast_live}
            label="Cast live when someone's at the door"
            onChange={(on) => onPatch({ cast_live: on })}
          />
        </div>
        {s.cast_live && s.cast_tvs.length === 0 && (
          <div className="mo-row mo-note-row">
            <span className="mo-row-s">Pick a TV below, or nothing is cast.</span>
          </div>
        )}
        {tvs === null ? (
          <div className="mo-row mo-note-row">
            <span className="mo-row-s">Finding the TVs…</span>
          </div>
        ) : rows.length === 0 ? (
          <div className="mo-row mo-note-row">
            <span className="mo-row-s">
              {unreachable ? "Couldn't reach the TVs right now." : "No TVs found on the network."}
            </span>
          </div>
        ) : (
          rows.map((t) => {
            const on = picked.has(t.id);
            return (
              <button
                key={t.id}
                type="button"
                className="mo-row"
                aria-pressed={on}
                onClick={() => toggle(t.id)}
              >
                <span className={`cam-check${on ? " on" : ""}`} aria-hidden="true">
                  {on && <CheckIcon size={14} />}
                </span>
                <span className="cam-grow">
                  <span className="mo-row-t">{t.name}</span>
                  {t.away && (
                    <span className="mo-row-s">
                      {unreachable
                        ? "Couldn't reach the TVs to check"
                        : "Picked before; not seen now"}
                    </span>
                  )}
                </span>
              </button>
            );
          })
        )}
        <div className="mo-row mo-note-row">
          <span className="mo-row-s">
            A TV that's already playing something is skipped, and your phone still gets the alert.
            It comes off 30 s after nobody's seen, and never stays past 3 minutes.
          </span>
        </div>
      </section>
    </>
  );
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** A choice row that also shows a value set some other way (the API's own bounds are wider). */
function withValue<T extends number>(choices: readonly T[], value: number): T[] {
  return choices.includes(value as T)
    ? [...choices]
    : [...choices, value as T].sort((a, b) => a - b);
}

// --- the zone editor

type Shape = "poly" | "box";

interface Draft {
  points: Pt[];
  closed: boolean;
}

export function ZoneEditor({
  camera,
  stillUrl,
  onLook,
  onGoWatch,
  onAim,
  onBack,
  onNotice,
}: {
  camera: CameraStatus;
  stillUrl: string | null;
  onLook: () => void;
  /** Send the camera to its watch view, the picture zones are drawn on. */
  onGoWatch: () => Promise<void>;
  onAim: () => void;
  onBack: () => void;
  onNotice: (words: string) => void;
}) {
  const [zones, setZones] = useState<CameraZones | null>(null);
  const [kind, setKind] = useState<ZoneKind>("watch");
  const [shape, setShape] = useState<Shape>("poly");
  const [draft, setDraft] = useState<Draft>({ points: [], closed: false });
  const [name, setName] = useState("");
  const [ignoreAll, setIgnoreAll] = useState(true);
  const [ignoreClasses, setIgnoreClasses] = useState<ObjectClass[]>(["vehicle"]);
  const [dots, setDots] = useState<Pt[]>([]);
  const [showDots, setShowDots] = useState(true);
  const [editing, setEditing] = useState<CameraZone | null>(null);
  const [saving, setSaving] = useState(false);
  const [going, setGoing] = useState(false);
  const pic = useRef<HTMLDivElement>(null);
  const [frame, onStill] = useStillShape();
  const dragFrom = useRef<Pt | null>(null);
  // The still is read once on open (Look again reads it again); the parent's arrow is new
  // each render, so the open reads it through a ref.
  const look = useRef(onLook);
  look.current = onLook;
  const id = camera.id;

  const load = useCallback(async () => {
    try {
      setZones(await api.cameraZones(id));
    } catch (e) {
      setZones({ view_id: null, zones: [] });
      onNotice(`Couldn't read the zones: ${errorText(e)}`);
    }
  }, [id, onNotice]);

  useEffect(() => {
    void load();
    look.current();
    let live = true;
    // "Today" is the owner's day, the one the counts API counts in, which it names; this
    // device's own zone stands in only when the counts can't be read.
    const ownerZone = api
      .motionCounts({ cameraId: id, days: 1 })
      .then((c) => c.timezone)
      .catch(() => Intl.DateTimeFormat().resolvedOptions().timeZone);
    Promise.all([api.motionEvents({ cameraId: id, limit: 200 }), ownerZone])
      .then(([rows, zone]) => {
        if (!live) return;
        const now = Date.now();
        setDots(
          rows
            .filter((e) => e.box && todayIn(e.created_at, zone, now))
            .map((e) => footOf(e.box as NonNullable<MotionEvent["box"]>)),
        );
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [id, load]);

  const atWatch = camera.watch_view !== null && camera.view === camera.watch_view;

  function reset() {
    setDraft({ points: [], closed: false });
    setName("");
    dragFrom.current = null;
  }

  function pointAt(e: PointerEvent): Pt | null {
    const rect = pic.current?.getBoundingClientRect();
    return rect ? pctOf(e.clientX, e.clientY, rect) : null;
  }

  function aspectNow(): number {
    const rect = pic.current?.getBoundingClientRect();
    return rect?.width && rect.height ? rect.width / rect.height : 16 / 9;
  }

  function down(e: PointerEvent) {
    if (draft.closed || !atWatch) return;
    const p = pointAt(e);
    if (!p) return;
    if (shape === "box") {
      dragFrom.current = p;
      setDraft({ points: boxFrom(p, p), closed: false });
      (e.target as Element).setPointerCapture?.(e.pointerId);
      return;
    }
    if (draft.points.length >= 3 && closesAt(p, draft.points[0], aspectNow())) {
      setDraft({ points: draft.points, closed: true });
      return;
    }
    // The box takes no more corners than this; past it only the close is left.
    if (draft.points.length >= MAX_ZONE_POINTS) return;
    setDraft({ points: [...draft.points, p], closed: false });
  }

  function move(e: PointerEvent) {
    const from = dragFrom.current;
    if (shape !== "box" || !from) return;
    const p = pointAt(e);
    if (p) setDraft({ points: boxFrom(from, p), closed: false });
  }

  function up(e: PointerEvent) {
    const from = dragFrom.current;
    if (shape !== "box" || !from) return;
    dragFrom.current = null;
    const p = pointAt(e);
    const points = p ? boxFrom(from, p) : draft.points;
    setDraft(hasArea(points) ? { points, closed: true } : { points: [], closed: false });
  }

  // A drag the browser takes away (a scroll, a system gesture) or loses capture of ends with
  // no pointerup: drop the half-dragged box, or the next tap would carry on from it.
  function cancelDrag() {
    if (!dragFrom.current) return;
    dragFrom.current = null;
    setDraft({ points: [], closed: false });
  }

  function undo() {
    if (draft.closed && shape === "poly") setDraft({ points: draft.points, closed: false });
    else if (shape === "box") reset();
    else setDraft({ points: draft.points.slice(0, -1), closed: false });
  }

  async function saveZone() {
    if (!draft.closed || !hasArea(draft.points)) return;
    setSaving(true);
    const zoneName = name.trim() || (kind === "watch" ? "Watch zone" : "Ignore zone");
    try {
      const made = await api.createCameraZone(id, {
        name: zoneName,
        kind,
        points: draft.points,
        ...(kind === "ignore" ? { rule: { classes: ignoreAll ? null : ignoreClasses } } : {}),
      });
      onNotice(`Saved ${made.name}`);
      reset();
      await load();
      // A watch zone's rules are the next thing to set: what, how long, when, who hears.
      if (made.kind === "watch") setEditing(made);
    } catch (e) {
      onNotice(errorText(e));
    } finally {
      setSaving(false);
    }
  }

  const list = zones?.zones ?? [];
  const drawing = draft.points.length > 0;
  return (
    <Page title={`Zones · ${camera.name}`} onBack={onBack}>
      {zones && zones.view_id === null ? (
        <section className="cam-card cam-none">
          <EyeIcon size={28} />
          <div className="cam-none-t">No watch view yet</div>
          <p className="cam-muted">
            Zones are drawn on the camera's watch view. Aim it, save a view, and mark it Watch.
          </p>
          <button type="button" className="cam-btn pri" onClick={onAim}>
            <MoveIcon size={18} />
            Aim {camera.name}
          </button>
        </section>
      ) : (
        <>
          <p className="mo-where">
            Zones for the <b>{camera.watch_view ?? "watch"}</b> view.{" "}
            {atWatch
              ? `${camera.name} is there now.`
              : `${camera.name} is at ${camera.view ?? "another spot"}, so this picture isn't it.`}
          </p>
          {!atWatch && camera.watch_view && (
            <button
              type="button"
              className="cam-btn pri block"
              disabled={going}
              onClick={async () => {
                setGoing(true);
                try {
                  await onGoWatch();
                } finally {
                  setGoing(false);
                }
              }}
            >
              {going ? "Going…" : `Go to ${camera.watch_view} to draw`}
            </button>
          )}
          <div className="cam-pic mo-draw" ref={pic} style={frame}>
            {stillUrl ? (
              <img
                src={stillUrl}
                alt={`${camera.name}, the watch view`}
                draggable={false}
                onLoad={onStill}
              />
            ) : (
              <div className="cam-pic-empty">Looking…</div>
            )}
            <svg
              viewBox="0 0 100 100"
              preserveAspectRatio="none"
              role="img"
              aria-label={drawing ? `Drawing, ${draft.points.length} corners` : "Zones"}
              className={`mo-svg${atWatch ? "" : " off"}`}
              onPointerDown={down}
              onPointerMove={move}
              onPointerUp={up}
              onPointerCancel={cancelDrag}
              onLostPointerCapture={cancelDrag}
            >
              <Hatch />
              <ZoneShapes zones={list} />
              {showDots &&
                dots.map(([x, y], i) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: dots are positions, not things.
                  <ellipse key={i} cx={x} cy={y} rx={0.7} ry={1.25} className="mo-dot" />
                ))}
              {drawing && (
                <>
                  {draft.closed ? (
                    <polygon
                      points={svgPoints(draft.points)}
                      className={`mo-zone ${kind} draft`}
                      vectorEffect="non-scaling-stroke"
                    />
                  ) : (
                    <polyline
                      points={svgPoints(draft.points)}
                      className={`mo-zone ${kind} draft open`}
                      vectorEffect="non-scaling-stroke"
                    />
                  )}
                  {draft.points.map(([x, y], i) => (
                    <ellipse
                      // biome-ignore lint/suspicious/noArrayIndexKey: a corner is its place in the shape.
                      key={i}
                      cx={x}
                      cy={y}
                      rx={i === 0 && !draft.closed ? 1.6 : 1.1}
                      ry={i === 0 && !draft.closed ? 2.8 : 2}
                      className="mo-corner"
                    />
                  ))}
                </>
              )}
            </svg>
            <ZoneNames zones={list} />
            {shape === "poly" && draft.points.length >= 3 && !draft.closed && (
              <span className="cam-badge tr">
                {draft.points.length >= MAX_ZONE_POINTS
                  ? `${MAX_ZONE_POINTS} corners is the most a zone keeps: tap the first dot to close`
                  : "Tap the first dot to close"}
              </span>
            )}
          </div>
          <div className="mo-tools" hidden={!atWatch}>
            <PickOne
              label="Zone kind"
              className="cam-pick mo-kind"
              options={[
                {
                  key: "watch",
                  label: (
                    <span className="mo-pick-ic">
                      <EyeIcon size={16} /> Watch
                    </span>
                  ),
                },
                {
                  key: "ignore",
                  label: (
                    <span className="mo-pick-ic">
                      <EyeOffIcon size={16} /> Ignore
                    </span>
                  ),
                },
              ]}
              value={kind}
              onPick={setKind}
            />
            <PickOne
              label="Shape"
              className="cam-pick mo-shape"
              options={[
                {
                  key: "poly",
                  label: (
                    <>
                      <PolyGlyph />
                      <span className="mo-sr">Corners</span>
                    </>
                  ),
                },
                {
                  key: "box",
                  label: (
                    <>
                      <BoxGlyph />
                      <span className="mo-sr">Box</span>
                    </>
                  ),
                },
              ]}
              value={shape}
              onPick={(k) => {
                setShape(k);
                reset();
              }}
            />
            <button
              type="button"
              className="cam-ibtn mo-undo"
              aria-label="Undo"
              disabled={!drawing}
              onClick={undo}
            >
              <UndoIcon size={20} />
            </button>
          </div>
          {!atWatch ? null : draft.closed ? (
            <section className="cam-card mo-pad mo-form">
              <input
                className="cam-input"
                aria-label="Zone name"
                placeholder={kind === "watch" ? "Name it: Path & gate" : "Name it: Street"}
                value={name}
                maxLength={MAX_ZONE_NAME}
                onChange={(e) => setName(e.target.value)}
              />
              {kind === "ignore" && (
                <>
                  <span className="cam-label">Ignore</span>
                  <PickOne
                    label="Ignore"
                    className="cam-pick"
                    options={IGNORE_PICK}
                    value={ignoreAll ? "all" : "some"}
                    onPick={(k) => setIgnoreAll(k === "all")}
                  />
                  {!ignoreAll && (
                    <ClassChips
                      label="Ignore only"
                      picked={ignoreClasses}
                      onToggle={(c) => setIgnoreClasses((p) => toggled(p, c))}
                    />
                  )}
                  <p className="mo-help">
                    {ignoreAll
                      ? "Motion here never reaches the detector. Someone who walks from here onto a watch zone is still seen there."
                      : "Only these are dropped here; anything else still counts."}
                  </p>
                </>
              )}
              <div className="mo-btns">
                <button
                  type="button"
                  className="cam-btn pri"
                  disabled={
                    saving || (kind === "ignore" && !ignoreAll && ignoreClasses.length === 0)
                  }
                  onClick={() => void saveZone()}
                >
                  {saving ? "Saving…" : "Save zone"}
                </button>
                <button type="button" className="cam-btn ghost" onClick={reset}>
                  Discard
                </button>
              </div>
            </section>
          ) : (
            <p className="mo-help">
              {shape === "poly"
                ? "Tap to add corners. A zone counts where an object stands, so draw the ground, not the air above it."
                : "Drag a box over the picture."}
            </p>
          )}
          <div className="mo-dots-row">
            <span className="mo-dot-key" aria-hidden="true" />
            <span className="cam-grow mo-row-s">Today's motion · {dots.length}</span>
            <Switch on={showDots} label="Show today's motion" onChange={setShowDots} />
          </div>
          <h3 className="cam-sec">Zones at {camera.watch_view ?? "the watch view"}</h3>
          {list.length === 0 ? (
            <p className="cam-empty">
              {zones === null ? "Loading…" : "No zones yet: nothing is watched until one is drawn."}
            </p>
          ) : (
            <div className="cam-card cam-list">
              {list.map((z) => (
                <button key={z.id} type="button" className="mo-row" onClick={() => setEditing(z)}>
                  <span className={`mo-ico ${z.kind === "watch" ? "steel" : ""}`}>
                    {z.kind === "watch" ? <PolyGlyph /> : <EyeOffIcon size={18} />}
                  </span>
                  <span className="cam-grow">
                    <span className="mo-row-t">{z.name}</span>
                    <span className="mo-row-s">{zoneSummary(z)}</span>
                  </span>
                  <ChevronRightIcon size={18} />
                </button>
              ))}
            </div>
          )}
        </>
      )}
      {editing && (
        <ZoneRulesSheet
          camera={camera}
          zone={editing}
          onDone={(words) => {
            setEditing(null);
            if (words) {
              onNotice(words);
              void load();
            }
          }}
        />
      )}
    </Page>
  );
}

function PolyGlyph() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M5 7l9-3 6 7-4 9-11-3z"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function BoxGlyph() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="4" y="5" width="16" height="14" rx="1.5" stroke="currentColor" strokeWidth="2" />
    </svg>
  );
}

// --- a zone's rules

export function ZoneRulesSheet({
  camera,
  zone,
  onDone,
}: {
  camera: CameraStatus;
  zone: CameraZone;
  /** Closed; `words` says what changed (and the zones are read again), or null for nothing. */
  onDone: (words: string | null) => void;
}) {
  const watch = watchRule(zone);
  const [name, setName] = useState(zone.name);
  const [rule, setRule] = useState<WatchRule>(
    watch ?? { classes: ["person"], min_dwell_s: 0, hours: null, action: "wake_jerv" },
  );
  const [ignore, setIgnore] = useState<ObjectClass[] | null>(
    watch ? null : ((zone.rule as IgnoreRule).classes ?? null),
  );
  const [arming, setArming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // Whether the camera's door answering is on: the zone's Answer switch does nothing without.
  const [answerDoor, setAnswerDoor] = useState<boolean | null>(null);
  const isWatch = watch !== null;
  useEffect(() => {
    if (!isWatch) return;
    let live = true;
    api
      .motionSettings(camera.id)
      .then((out) => live && setAnswerDoor(!!out.settings.answer_door))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [camera.id, isWatch]);
  const sounds = rule.classes.filter((c) => SOUND_CLASSES.includes(c));

  async function save() {
    setBusy(true);
    setProblem(null);
    try {
      await api.updateCameraZone(camera.id, zone.id, {
        name: name.trim() || zone.name,
        rule: watch ? rule : { classes: ignore },
      });
      onDone(`Saved ${name.trim() || zone.name}`);
    } catch (e) {
      setProblem(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    setBusy(true);
    try {
      await api.deleteCameraZone(camera.id, zone.id);
      onDone(`Deleted ${zone.name}`);
    } catch (e) {
      setProblem(errorText(e));
      setBusy(false);
    }
  }

  return (
    <Sheet title={zone.name} onClose={() => onDone(null)}>
      <div className="mo-sheet">
        <span className={`cam-tag ${watch ? "mo-steel" : ""}`}>{watch ? "Watch" : "Ignore"}</span>
        <label className="mo-field">
          <span className="cam-label">Name</span>
          <input
            className="cam-input"
            value={name}
            maxLength={MAX_ZONE_NAME}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        {watch ? (
          <>
            <span className="cam-label">Alert on</span>
            <ClassChips
              label="Alert on"
              options={[...CLASSES, ...SOUND_CLASSES]}
              picked={rule.classes}
              onToggle={(c) => setRule({ ...rule, classes: toggled(rule.classes, c) })}
            />
            {sounds.length > 0 && (
              <p className="mo-help">
                {sounds.map(classLabel).join(", ")}: heard by the camera&apos;s microphone, so it
                alerts at once, with no wait and no sureness check.
              </p>
            )}
            <span className="cam-label">Only if it stays</span>
            <Choices
              label="Only if it stays"
              value={rule.min_dwell_s}
              options={withValue(DWELL_CHOICES, rule.min_dwell_s)}
              word={(v) => (v === 0 ? "Any" : seconds(v))}
              onPick={(v) => setRule({ ...rule, min_dwell_s: v })}
            />
            <span className="cam-label">When</span>
            <Choices
              label="When"
              value={rule.hours ? "set" : "always"}
              options={["always", "set"] as const}
              word={(v) => (v === "always" ? "Always" : "Set hours")}
              onPick={(v) =>
                setRule({
                  ...rule,
                  hours: v === "always" ? null : (rule.hours ?? { start: "08:00", end: "20:00" }),
                })
              }
            />
            {rule.hours && (
              <div className="mo-hours">
                <input
                  type="time"
                  className="cam-input mo-time"
                  aria-label="From"
                  value={rule.hours.start}
                  onChange={(e) =>
                    e.target.value &&
                    setRule({
                      ...rule,
                      hours: { ...(rule.hours ?? { start: "", end: "" }), start: e.target.value },
                    })
                  }
                />
                <span className="cam-faint">to</span>
                <input
                  type="time"
                  className="cam-input mo-time"
                  aria-label="Until"
                  value={rule.hours.end}
                  onChange={(e) =>
                    e.target.value &&
                    setRule({
                      ...rule,
                      hours: { ...(rule.hours ?? { start: "", end: "" }), end: e.target.value },
                    })
                  }
                />
              </div>
            )}
            <span className="cam-label">Then</span>
            <PickOne
              label="Then"
              className="cam-pick"
              options={ACTIONS.map((a) => ({ key: a.action, label: a.pick }))}
              value={rule.action}
              onPick={(action) => setRule({ ...rule, action })}
            />
            <p className="mo-help">
              {rule.action === "notify"
                ? `No jerv, just “Person at ${name || zone.name}”`
                : ACTIONS.find((a) => a.action === rule.action)?.sub}
            </p>
            <div className="mo-row">
              <span className="cam-grow">
                <span className="mo-row-t">Answer at the door</span>
                <span
                  className={`mo-row-s${rule.answer && answerDoor === false ? " cam-warn" : ""}`}
                >
                  {answerDoor === false
                    ? "Does nothing yet: this camera's door is set to Just alert me (its door page, At the door)"
                    : "jerv talks to whoever it is, after the camera's wait if you haven't picked"}
                </span>
              </span>
              <Switch
                on={!!rule.answer}
                label="Answer at the door"
                onChange={(on) => setRule({ ...rule, answer: on })}
              />
            </div>
          </>
        ) : (
          <>
            <span className="cam-label">Ignore</span>
            <PickOne
              label="Ignore"
              className="cam-pick"
              options={IGNORE_PICK}
              value={ignore === null ? "all" : "some"}
              onPick={(k) => setIgnore(k === "all" ? null : (ignore ?? ["vehicle"]))}
            />
            {ignore !== null && (
              <ClassChips
                label="Ignore only"
                picked={ignore}
                onToggle={(c) => setIgnore(toggled(ignore, c))}
              />
            )}
          </>
        )}
        {problem && <p className="cam-warn cam-refusal">{problem}</p>}
        <div className="mo-btns">
          <button
            type="button"
            className={`cam-btn${arming ? " mo-danger armed" : " mo-danger"}`}
            disabled={busy}
            onClick={() => (arming ? void remove() : setArming(true))}
          >
            <TrashIcon size={16} />
            {arming ? "Tap again" : "Delete"}
          </button>
          <button
            type="button"
            className="cam-btn pri mo-grow-btn"
            disabled={busy || (watch !== null && rule.classes.length === 0) || ignore?.length === 0}
            onClick={() => void save()}
          >
            {busy ? "Saving…" : "Save"}
          </button>
        </div>
      </div>
    </Sheet>
  );
}

// --- motion in Activity

export function CountsStrip({ counts }: { counts: TodayCounts }) {
  const cells: { n: number; label: string; tone?: string }[] = [
    { n: counts.motion, label: "motion" },
    { n: counts.dropped, label: "dropped" },
    { n: counts.logged, label: "logged" },
    { n: counts.woke, label: "woke jerv", tone: "violet" },
  ];
  return (
    <section className="cam-card mo-counts" aria-label="Today's motion">
      {cells.map((c) => (
        <div key={c.label} className={`mo-count${c.tone ? ` ${c.tone}` : ""}`}>
          <b className="cam-mono">{c.n}</b>
          <span>{c.label}</span>
        </div>
      ))}
    </section>
  );
}

function EventThumb({ e }: { e: MotionEvent }) {
  const [broken, setBroken] = useState(false);
  if (e.image_id && !broken) {
    return (
      <span className="mo-thumb">
        <img
          className="cam-thumb"
          src={generatedImageThumbUrl(e.image_id)}
          alt=""
          loading="lazy"
          onError={() => setBroken(true)}
        />
        {e.box && (
          <i
            style={{
              left: `${e.box.x}%`,
              top: `${e.box.y}%`,
              width: `${e.box.w}%`,
              height: `${e.box.h}%`,
            }}
          />
        )}
      </span>
    );
  }
  return (
    <span className="cam-thumb none" aria-hidden="true">
      <EyeIcon size={18} />
    </span>
  );
}

export function MotionRow({ e, onOpen }: { e: MotionEvent; onOpen: (e: MotionEvent) => void }) {
  const { verb, rest } = eventTitle(e);
  const tag = outcomeTag(e);
  return (
    <button type="button" className="cam-row" onClick={() => onOpen(e)}>
      <EventThumb e={e} />
      <span className="cam-grow">
        <span className="cam-row-t">
          <b>{verb}</b>
          {rest && ` · ${rest}`}
        </span>
        <span className="cam-row-s">
          <span className={`mo-tag ${tag.tone}`}>{tag.text}</span>
          <span className="cam-ell">
            {clock(e.created_at)} · {e.camera_name}
          </span>
        </span>
      </span>
      <span className="cam-chev" aria-hidden="true">
        <ChevronRightIcon size={18} />
      </span>
    </button>
  );
}

export function DroppedRow({
  events,
  onOpen,
}: {
  events: MotionEvent[];
  onOpen: (events: MotionEvent[]) => void;
}) {
  return (
    <button type="button" className="cam-row" onClick={() => onOpen(events)}>
      <span className="cam-thumb none" aria-hidden="true">
        <EyeOffIcon size={18} />
      </span>
      <span className="cam-grow">
        <span className="cam-row-t">
          <b>{events.length} dropped</b> · {timeSpan(events)}
        </span>
        <span className="cam-row-s">
          <span className="cam-ell">{dropSummary(events)}</span>
        </span>
      </span>
      <span className="cam-chev" aria-hidden="true">
        <ChevronRightIcon size={18} />
      </span>
    </button>
  );
}

/** A folded run of dropped motion, opened: why, then some of them. */
export function DroppedSheet({
  events,
  onOpen,
  onZones,
  onClose,
}: {
  events: MotionEvent[];
  onOpen: (e: MotionEvent) => void;
  onZones: ((cameraId: string) => void) | null;
  onClose: () => void;
}) {
  const why = dropReasons(events);
  const most = why[0]?.count ?? 1;
  const cams = new Set(events.map((e) => e.camera_id));
  const only = cams.size === 1 ? events[0] : undefined;
  return (
    <Sheet title={`${events.length} dropped · ${timeSpan(events)}`} onClose={onClose}>
      <div className="mo-sheet">
        <span className="cam-label">Why</span>
        <div className="cam-card mo-pad mo-why">
          {why.map((w) => (
            <div key={w.key} className="mo-why-row">
              <span className="mo-why-t">
                <span>{w.label}</span>
                <span className="cam-mono">{w.count}</span>
              </span>
              <span className="mo-bar">
                <i style={{ width: `${Math.max(2, (w.count / most) * 100)}%` }} />
              </span>
            </div>
          ))}
        </div>
        <span className="cam-label">Some of them</span>
        <div className="cam-card cam-list">
          {events.slice(0, 5).map((e) => (
            <MotionRow key={e.id} e={e} onOpen={onOpen} />
          ))}
        </div>
        <p className="mo-help">
          Stills of dropped motion are kept a day, so a miss can be checked. Nothing here woke jerv.
        </p>
        {onZones && only && (
          <button type="button" className="cam-btn block" onClick={() => onZones(only.camera_id)}>
            <PolyGlyph />
            Edit {only.camera_name}'s zones
          </button>
        )}
      </div>
    </Sheet>
  );
}

// --- the event a motion notification opens

/** The still with what was seen boxed and the zone it hit drawn under it. */
function EventStill({ e, zone }: { e: MotionEvent; zone: CameraZone | null }) {
  const [broken, setBroken] = useState(false);
  const [frame, onStill] = useStillShape();
  return (
    <div className="cam-pic mo-event-pic" style={broken ? undefined : frame}>
      {e.image_id && !broken ? (
        <img
          src={generatedImageUrl(e.image_id)}
          alt={`${e.camera_name} at ${clock(e.created_at)}`}
          onLoad={onStill}
          onError={() => setBroken(true)}
        />
      ) : (
        <div className="cam-pic-empty">
          <EyeOffIcon size={28} />
          <span>{e.image_id ? "The still is gone" : "No still was kept"}</span>
        </div>
      )}
      {zone && (
        <svg
          className="mo-svg still"
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <Hatch />
          <ZoneShapes zones={[zone]} highlight={zone.id} />
        </svg>
      )}
      {e.box && (
        <span
          className="mo-box"
          style={{
            left: `${e.box.x}%`,
            top: `${e.box.y}%`,
            width: `${e.box.w}%`,
            height: `${e.box.h}%`,
          }}
        >
          <b>{boxLabel(e)}</b>
        </span>
      )}
      {zone && <span className="cam-badge bl">{zone.name}</span>}
      <span className="cam-badge tr cam-mono">{clock(e.created_at)}</span>
    </div>
  );
}

export function EventPage({
  eventId,
  onBack,
  onOpenSession,
  onAim,
  onZones,
  onNotice,
}: {
  eventId: string;
  onBack: () => void;
  onOpenSession: (sessionId: string) => void;
  onAim: (cameraId: string) => void;
  onZones: (cameraId: string) => void;
  onNotice: (words: string) => void;
}) {
  const [event, setEvent] = useState<MotionEvent | null>(null);
  const [zones, setZones] = useState<CameraZones | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [ignoring, setIgnoring] = useState(false);

  useEffect(() => {
    let live = true;
    setEvent(null);
    setZones(null);
    setProblem(null);
    api
      .motionEvent(eventId)
      .then((e) => {
        if (!live) return;
        setEvent(e);
        return api.cameraZones(e.camera_id).then((z) => live && setZones(z));
      })
      .catch((e) => {
        if (!live) return;
        setProblem(
          e instanceof ApiError && e.status === 404
            ? "That event is gone: events are kept as long as the camera's settings say."
            : errorText(e),
        );
      });
    return () => {
      live = false;
    };
  }, [eventId]);

  const zone = useMemo(
    () => zones?.zones.find((z) => z.id === event?.zone_id) ?? null,
    [zones, event],
  );
  const title = event ? `${event.camera_name} · ${clock(event.created_at)}` : "Motion";
  const tag = event ? outcomeTag(event) : null;
  return (
    <Page title={title} onBack={onBack}>
      {problem ? (
        <div className="cam-banner bad">
          <div className="cam-banner-t">Couldn't open that motion</div>
          <p>{problem}</p>
        </div>
      ) : !event || !tag ? (
        <p className="cam-empty">Loading…</p>
      ) : (
        <>
          <EventStill e={event} zone={zone} />
          <div className="cam-chips wrap mo-event-tags">
            <span className="mo-tag amber">{classLabel(event.classes[0])}</span>
            {event.classes.slice(1).map((c) => (
              <span key={c} className="mo-tag gray">
                {classLabel(c)}
              </span>
            ))}
            {event.zone_name && <span className="mo-tag steel">{event.zone_name}</span>}
            <span className={`mo-tag ${tag.tone}`}>{tag.text}</span>
            {event.quiet && <span className="mo-tag gray">quiet hours</span>}
            <span className="cam-faint">{dayLabel(event.created_at)}</span>
          </div>
          {event.jerv_said.trim() && (
            <section className="cam-card mo-pad mo-said">
              <span className="mo-said-h">
                <BotIcon size={14} /> jerv looked
              </span>
              <p>{event.jerv_said.replace(/^(TELL|QUIET):\s*/, "")}</p>
            </section>
          )}
          <div className="mo-actions">
            <button type="button" className="cam-btn pri" onClick={() => onAim(event.camera_id)}>
              <MoveIcon size={18} />
              Look now
            </button>
            {event.alert_session_id && (
              <button
                type="button"
                className="cam-btn"
                onClick={() => onOpenSession(event.alert_session_id as string)}
              >
                <MessageIcon size={18} />
                Ask jerv
              </button>
            )}
            <button type="button" className="cam-btn" onClick={onBack}>
              Dismiss
            </button>
          </div>
          <button type="button" className="cam-btn block ghost" onClick={() => setIgnoring(true)}>
            <EyeOffIcon size={18} />
            Not interesting: ignore things like this
          </button>
        </>
      )}
      {ignoring && event && (
        <IgnoreSheet
          event={event}
          zones={zones}
          zone={zone}
          onDone={(words) => {
            setIgnoring(false);
            if (words) onNotice(words);
          }}
          onZones={() => {
            setIgnoring(false);
            onZones(event.camera_id);
          }}
        />
      )}
    </Page>
  );
}

/** A package visit (what a package alert opens): the after still with what changed boxed,
 *  the before beside it, what came of it, and jerv's words. */
export function PackagePage({
  packageId,
  onBack,
  onOpenSession,
  onAim,
}: {
  packageId: string;
  onBack: () => void;
  onOpenSession: (sessionId: string) => void;
  onAim: (cameraId: string) => void;
}) {
  const [visit, setVisit] = useState<PackageVisit | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [broken, setBroken] = useState<Record<string, boolean>>({});
  const [frame, onStill] = useStillShape();

  useEffect(() => {
    let live = true;
    setVisit(null);
    setProblem(null);
    api
      .packageVisit(packageId)
      .then((v) => live && setVisit(v))
      .catch((e) => {
        if (!live) return;
        setProblem(
          e instanceof ApiError && e.status === 404
            ? "That visit is gone: visits are kept as long as the camera's events."
            : errorText(e),
        );
      });
    return () => {
      live = false;
    };
  }, [packageId]);

  const title = visit ? `${visit.camera_name} · ${clock(visit.started_at)}` : "Package";
  const after = visit?.after_image_id ?? null;
  const before = visit?.before_image_id ?? null;
  const said = visit?.jerv_said.replace(/^(PACKAGE|NONE):\s*/, "").trim() ?? "";
  return (
    <Page title={title} onBack={onBack}>
      {problem ? (
        <div className="cam-banner bad">
          <div className="cam-banner-t">Couldn't open that visit</div>
          <p>{problem}</p>
        </div>
      ) : !visit ? (
        <p className="cam-empty">Loading…</p>
      ) : (
        <>
          <div className="cam-pic mo-event-pic" style={after && !broken.after ? frame : undefined}>
            {after && !broken.after ? (
              <img
                src={generatedImageUrl(after)}
                alt={`${visit.camera_name} after the visit`}
                onLoad={onStill}
                onError={() => setBroken((b) => ({ ...b, after: true }))}
              />
            ) : (
              <div className="cam-pic-empty">
                <EyeOffIcon size={28} />
                <span>{after ? "The still is gone" : "No after still yet"}</span>
              </div>
            )}
            {visit.box && after && !broken.after && (
              <span
                className="mo-box"
                style={{
                  left: `${visit.box.x}%`,
                  top: `${visit.box.y}%`,
                  width: `${visit.box.w}%`,
                  height: `${visit.box.h}%`,
                }}
              >
                <b>New</b>
              </span>
            )}
            <span className="cam-badge bl">After</span>
            {visit.checked_at && (
              <span className="cam-badge tr cam-mono">{clock(visit.checked_at)}</span>
            )}
          </div>
          {before && !broken.before && (
            <div className="mo-before">
              <img
                src={generatedImageThumbUrl(before)}
                alt={`${visit.camera_name} before the visit`}
                onError={() => setBroken((b) => ({ ...b, before: true }))}
              />
              <span className="mo-row-s">Before · {clock(visit.started_at)}</span>
            </div>
          )}
          <div className="cam-chips wrap mo-event-tags">
            <span className={`mo-tag ${visit.state === "left" ? "amber" : "gray"}`}>
              {packageState(visit)}
            </span>
            <span className="cam-faint">{dayLabel(visit.started_at)}</span>
          </div>
          {said && (
            <section className="cam-card mo-pad mo-said">
              <span className="mo-said-h">
                <BotIcon size={14} /> jerv looked
              </span>
              <p>{said}</p>
            </section>
          )}
          <div className="mo-actions">
            <button type="button" className="cam-btn pri" onClick={() => onAim(visit.camera_id)}>
              <MoveIcon size={18} />
              Look now
            </button>
            {visit.alert_session_id && (
              <button
                type="button"
                className="cam-btn"
                onClick={() => onOpenSession(visit.alert_session_id as string)}
              >
                <MessageIcon size={18} />
                Ask jerv
              </button>
            )}
            <button type="button" className="cam-btn" onClick={onBack}>
              Dismiss
            </button>
          </div>
        </>
      )}
    </Page>
  );
}

type IgnoreWay = "spot" | "spot-class" | "log";

/** "Not interesting": the ways the API offers to stop it happening again. */
function IgnoreSheet({
  event,
  zones,
  zone,
  onDone,
  onZones,
}: {
  event: MotionEvent;
  zones: CameraZones | null;
  zone: CameraZone | null;
  onDone: (words: string | null) => void;
  onZones: () => void;
}) {
  const cls = event.classes[0] as ObjectClass | undefined;
  const known = cls && CLASSES.includes(cls) ? cls : null;
  const watch = zone ? watchRule(zone) : null;
  const ways: { way: IgnoreWay; label: string; sub: string; ok: boolean }[] = [
    {
      way: "spot",
      label: "Anything in this spot",
      sub: "makes an ignore zone around this box",
      ok: !!event.box && !!zones?.view_id,
    },
    {
      way: "spot-class",
      label: known ? `${CLASS_PLURAL[known]} in this spot` : "Things like this in this spot",
      sub: "an ignore zone that drops only these; anything else still counts",
      ok: !!event.box && !!zones?.view_id && known !== null,
    },
    {
      way: "log",
      label: zone ? `${zone.name}: just log` : "The zone: just log",
      sub: "changes the zone's rule for good; still in Activity, nobody told",
      ok: !!watch && watch.action !== "log",
    },
  ];
  const first = ways.find((w) => w.ok)?.way ?? null;
  const [way, setWay] = useState<IgnoreWay | null>(first);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function save() {
    if (!way) return;
    setBusy(true);
    setProblem(null);
    try {
      if (way === "log" && zone && watch) {
        await api.updateCameraZone(event.camera_id, zone.id, { rule: { ...watch, action: "log" } });
        onDone(`${zone.name} now just logs`);
        return;
      }
      if (!event.box || !zones?.view_id) return;
      const what = way === "spot-class" && known ? CLASS_LABEL[known] : "Anything";
      const made = await api.createCameraZone(event.camera_id, {
        name: `${what} here · ${clock(event.created_at)}`,
        kind: "ignore",
        points: zoneAround(event.box),
        rule: { classes: way === "spot-class" && known ? [known] : null },
        view_id: zones.view_id,
      });
      onDone(`Made ignore zone ${made.name}`);
    } catch (e) {
      setProblem(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet title="Ignore things like this" onClose={() => onDone(null)}>
      <div className="mo-sheet">
        <div className="cam-card cam-list" role="radiogroup" aria-label="Ignore things like this">
          {ways.map((w) => (
            <button
              key={w.way}
              type="button"
              // biome-ignore lint/a11y/useSemanticElements: a full-width row with a title and a line under it, as the rules sheet's.
              role="radio"
              aria-checked={way === w.way}
              className="mo-row mo-radio"
              disabled={!w.ok}
              onClick={() => setWay(w.way)}
            >
              <span className={`mo-radio-dot${way === w.way ? " on" : ""}`} aria-hidden="true" />
              <span className="cam-grow">
                <span className="mo-row-t">{w.label}</span>
                <span className="mo-row-s">{w.sub}</span>
              </span>
            </button>
          ))}
        </div>
        {!first && (
          <p className="mo-help">
            Nothing here fits this one: it has no box to make a zone from, and no watch zone to
            change.
          </p>
        )}
        {problem && <p className="cam-warn cam-refusal">{problem}</p>}
        <button
          type="button"
          className="cam-btn pri block"
          disabled={busy || !way}
          onClick={() => void save()}
        >
          {busy ? "Saving…" : "Save"}
        </button>
        <button type="button" className="cam-btn ghost block" onClick={onZones}>
          <PencilIcon size={16} />
          Draw it myself in Zones
        </button>
      </div>
    </Sheet>
  );
}

/** The camera card's amber line while it points away from its watch view. */
export function NotWatching({
  line,
  onGoBack,
  going,
}: {
  line: string;
  onGoBack: () => void;
  going: boolean;
}) {
  return (
    <output className="mo-away">
      <EyeOffIcon size={16} />
      <span className="cam-grow">
        <b>Not watching</b>
        <span>{line}</span>
      </span>
      <button type="button" className="cam-btn mo-away-btn" disabled={going} onClick={onGoBack}>
        {going ? "Going…" : "Go back now"}
      </button>
    </output>
  );
}
