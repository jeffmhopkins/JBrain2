// Cameras: the camera wall (docs/plans/LAN_CAMERAS_PLAN.md W3c; the owner's pick is mock A,
// docs/mocks/camera-screens/a-camera-wall.html). The owner has two cameras and always will, so
// every camera gets a full-width card with its latest still, stacked; Aim is a bottom sheet
// over the wall, and Activity lists what jerv, its tasks and the owner looked at and moved.
//
// Every still is a login and a snapshot on the camera, so stills refresh only while they are
// on screen: the wall's slowly, the Aim sheet's quickly (and the wall's pause under it).
// Motion (zones, events, alerts) comes in W3b/W3d; its events join the Activity tab.
//
// Cast puts a camera live on a TV (W3d, mock docs/mocks/camera-screens/live-cast.html) or casts
// its still; a camera live on a TV says so on its card, with +5 min and Stop.
//
// Motion (CameraMotion.tsx) adds a page per camera for its detection settings, the zone
// editor, and the event a motion alert opens; its events join Activity as a third kind of row.
//
// The front door (DoorPage.tsx, docs/plans/DOOR_TALK_PLAN.md A4) is a page per camera too: the
// live view where the owner lets jerv answer or talks themselves. An alert whose camera has an
// answer waiting or a conversation running opens it over the event; Visitors lists the past ones.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type CameraActivity,
  type CameraDirection,
  type CameraLiveCast,
  type CameraStatus,
  type CameraView,
  type CastTv,
  type DetectionSettings,
  type MotionCounts,
  type MotionEvent,
  api,
  generatedImageThumbUrl,
} from "../api/client";
import { backLine, buildFeed, byTime, feedFloor, notWatching, todayCounts } from "../cameraMotion";
import {
  AIM_REFRESH_MS,
  type ActivityFilter,
  CAST_SECONDS,
  LIVE_MORE_S,
  LIVE_SECONDS,
  NO_FILTER,
  STEPS,
  STEP_DEFAULT,
  type Step,
  WALL_REFRESH_MS,
  type Who,
  activitySub,
  activityTitle,
  blobBase64,
  cardLine,
  clock,
  dayLabel,
  filterActivity,
  liveLine,
  liveSecondsLabel,
  opensTo,
  stillAge,
  whoLabel,
  whoOf,
} from "../cameras";
import { resultTitle, secondsLabel, tvWords } from "../cast";
import { PickOne } from "../components/PickOne";
import { Sheet } from "../components/Sheet";
import {
  BotIcon,
  CastIcon,
  CheckIcon,
  ChevronDownIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ChevronUpIcon,
  ClockIcon,
  EyeIcon,
  HomeIcon,
  MicIcon,
  MoreIcon,
  MoveIcon,
  PencilIcon,
  PlaceIcon,
  RefreshIcon,
  SlidersIcon,
  TrashIcon,
  UserIcon,
  WebcamIcon,
  ZapIcon,
} from "../components/icons";
import { useForeground } from "../visibility";
import {
  CountsStrip,
  DetectionPage,
  DroppedRow,
  DroppedSheet,
  EventPage,
  MotionRow,
  NotWatching,
  PackagePage,
  ZoneEditor,
} from "./CameraMotion";
import { DoorPage } from "./DoorPage";
import { DoorVisitors } from "./DoorVisitors";
import "./cameras.css";
import "./cameraMotion.css";
import { useLastValue } from "../lastValue";

type Tab = "cameras" | "activity" | "visitors";
const TAB_LABEL: Record<Tab, string> = {
  cameras: "Cameras",
  activity: "Activity",
  visitors: "Visitors",
};
/** A page over the tabs: one camera's detection settings, zones or front door, or one motion
 *  event (`event` on a door page: the alert it was opened from). */
type MotionPage =
  | { kind: "detection"; id: string }
  | { kind: "zones"; id: string }
  | { kind: "event"; id: string }
  | { kind: "package"; id: string }
  | { kind: "door"; id: string; event?: string | null; talk?: string | null };

const NOTICE_MS = 3000;
const ACTIVITY_PAGE = 50;
// The age badges tick on their own; a still's age is the only thing that moves between reads.
const TICK_MS = 5000;

interface Still {
  url: string;
  blob: Blob;
  at: number;
}

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

/** Every camera's latest still, shared by the wall and the Aim sheet so a look from either
 *  shows on both. Object URLs are revoked as they are replaced and when the screen goes; a
 *  read still out when it goes is aborted, and one that lands anyway mints no URL. */
function useStills() {
  const [stills, setStills] = useState<Record<string, Still>>({});
  const [failed, setFailed] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState<Set<string>>(new Set());
  const urls = useRef(new Map<string, string>());
  const inFlight = useRef(new Set<string>());
  const alive = useRef(true);
  const reads = useRef(new Set<AbortController>());

  useEffect(() => {
    alive.current = true;
    const held = urls.current;
    const out = reads.current;
    return () => {
      alive.current = false;
      for (const c of out) c.abort();
      out.clear();
      for (const u of held.values()) URL.revokeObjectURL(u);
      held.clear();
    };
  }, []);

  const refresh = useCallback(async (id: string) => {
    // One read per camera at a time: a slow camera must not pile up snapshots.
    if (inFlight.current.has(id)) return;
    inFlight.current.add(id);
    const read = new AbortController();
    reads.current.add(read);
    setLoading((s) => new Set(s).add(id));
    try {
      const blob = await api.cameraStill(id, read.signal);
      if (!alive.current) return;
      const url = URL.createObjectURL(blob);
      const old = urls.current.get(id);
      if (old) URL.revokeObjectURL(old);
      urls.current.set(id, url);
      setStills((s) => ({ ...s, [id]: { url, blob, at: Date.now() } }));
      setFailed((f) => {
        const { [id]: _gone, ...rest } = f;
        return rest;
      });
    } catch (e) {
      if (alive.current) setFailed((f) => ({ ...f, [id]: errorText(e) }));
    } finally {
      inFlight.current.delete(id);
      reads.current.delete(read);
      if (alive.current) {
        setLoading((s) => {
          const next = new Set(s);
          next.delete(id);
          return next;
        });
      }
    }
  }, []);

  return { stills, failed, loading, refresh };
}

function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), TICK_MS);
    return () => window.clearInterval(t);
  }, []);
  return now;
}

export interface CamerasScreenProps {
  onOpenSession: (sessionId: string) => void;
  onOpenTasks: () => void;
  onOpenSettings: () => void;
  /** A motion notification's event, to open over the wall (the app hands it once). */
  openEvent?: string | null;
  onOpenEventDone?: () => void;
  /** A package alert's visit, to open over the wall (the app hands it once). */
  openPackage?: string | null;
  onOpenPackageDone?: () => void;
  /** A door notification's camera and conversation, to open its live view (handed once). */
  openDoor?: { camera: string; talk: string } | null;
  onOpenDoorDone?: () => void;
}

export function CamerasScreen({
  onOpenSession,
  onOpenTasks,
  onOpenSettings,
  openEvent = null,
  onOpenEventDone,
  openPackage = null,
  onOpenPackageDone,
  openDoor = null,
  onOpenDoorDone,
}: CamerasScreenProps) {
  const [tab, setTab] = useState<Tab>("cameras");
  // Pages stack: Zones opened from Detection goes back to Detection, not the wall.
  const [pages, setPages] = useState<MotionPage[]>([]);
  const page = pages[pages.length - 1] ?? null;
  const [menuId, setMenuId] = useState<string | null>(null);
  const [dropped, setDropped] = useState<MotionEvent[] | null>(null);
  const [events, setEvents] = useState<MotionEvent[]>([]);
  const [eventsMore, setEventsMore] = useState(false);
  const [counts, setCounts] = useState<MotionCounts | null>(null);
  const [detection, setDetection] = useState<Record<string, DetectionSettings>>({});
  const [going, setGoing] = useState<string | null>(null);
  // Opens on the wall the last visit read, so the tiles are up at once and the stills fill in.
  const [cameras, setCameras, camerasKeptAt] = useLastValue<CameraStatus[]>(
    "cameras.status",
    keptCameras,
  );
  // Only the newest read lands, and an aim or a move made on the wall retires every read
  // already out, so an older answer can't put the camera back where it was.
  const cameraReads = useRef(0);
  // Whether each camera answers is the box's to say: until a read lands, the kept copy's
  // online flags are not shown as live — not after an aim, and not after a failed read.
  const [unchecked, setUnchecked] = useState(() => camerasKeptAt !== null);
  const cameraReadOut = useRef(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [activity, setActivity] = useState<CameraActivity[] | null>(null);
  const [more, setMore] = useState(false);
  const [filter, setFilter] = useState<ActivityFilter>(NO_FILTER);
  const [aimId, setAimId] = useState<string | null>(null);
  const [castId, setCastId] = useState<string | null>(null);
  const [castMode, setCastMode] = useState<CastMode>("live");
  const [live, setLive] = useState<CameraLiveCast[]>([]);
  const [notice, setNotice] = useState("");
  const foreground = useForeground();
  const now = useNow();
  const { stills, failed, loading, refresh } = useStills();

  const loadCameras = useCallback(
    async (fresh = false) => {
      const n = ++cameraReads.current;
      cameraReadOut.current = true;
      try {
        const got = await api.camerasStatus(fresh);
        if (n !== cameraReads.current) return;
        setCameras(got);
        setUnchecked(false);
        setLoadError(null);
      } catch (e) {
        if (n === cameraReads.current) setLoadError(errorText(e));
      } finally {
        if (n === cameraReads.current) cameraReadOut.current = false;
      }
    },
    [setCameras],
  );

  // Each first-page read starts a new generation; an older page (or an earlier first page)
  // that lands after a newer first page would graft rows onto a list it wasn't read from.
  const activityGen = useRef(0);
  const loadActivity = useCallback(async () => {
    const gen = ++activityGen.current;
    // Motion is its own read: a box without detection running (503) still lists the log.
    const motion = api
      .motionEvents({ limit: ACTIVITY_PAGE })
      .then((rows) => {
        if (gen !== activityGen.current) return;
        setEvents(rows);
        setEventsMore(rows.length === ACTIVITY_PAGE);
      })
      .catch(() => {});
    try {
      const rows = await api.cameraActivity({ limit: ACTIVITY_PAGE });
      if (gen !== activityGen.current) return;
      setActivity(rows);
      setMore(rows.length === ACTIVITY_PAGE);
    } catch {
      if (gen === activityGen.current) setActivity((a) => a ?? []);
    }
    await motion;
  }, []);

  const countsCamera = useRef<string | null>(null);
  const loadCounts = useCallback(async (cameraId: string | null) => {
    countsCamera.current = cameraId;
    try {
      const out = await api.motionCounts(cameraId ? { cameraId, days: 1 } : { days: 1 });
      if (countsCamera.current === cameraId) setCounts(out);
    } catch {
      if (countsCamera.current === cameraId) setCounts(null);
    }
  }, []);

  const loadLive = useCallback(async () => {
    try {
      setLive(await api.cameraLiveCasts());
    } catch {
      // The badge is a nicety: an old box without the route, or a blip, shows nothing live.
    }
  }, []);

  useEffect(() => {
    void loadCameras();
    void loadActivity();
    void loadLive();
    void loadCounts(null);
  }, [loadCameras, loadActivity, loadLive, loadCounts]);

  // Each camera's detection settings, for the card's "Not watching" line: a database read,
  // not a camera login, so once per screen and after the settings page saves.
  const camIds = (cameras ?? []).map((c) => c.id).join(",");
  useEffect(() => {
    if (!camIds) return;
    let alive = true;
    for (const id of camIds.split(",")) {
      api
        .motionSettings(id)
        .then((out) => alive && setDetection((d) => ({ ...d, [id]: out.settings })))
        .catch(() => {});
    }
    return () => {
      alive = false;
    };
  }, [camIds]);

  useEffect(() => {
    if (!openEvent) return;
    setPages([{ kind: "event", id: openEvent }]);
    onOpenEventDone?.();
    // Someone at the door: the alert opens the live view, with the event a page back. Not
    // undone with the effect: the app clears `openEvent` as soon as it's handed over. The
    // stack check is the guard instead: the owner moved on, and it changes nothing.
    api
      .motionEvent(openEvent)
      .then(async (e) => {
        const door = await api.doorState(e.camera_id);
        if (!door.waiting && !door.talk_id) return;
        setPages((p) =>
          p.length === 1 && p[0]?.kind === "event" && p[0].id === openEvent
            ? [...p, { kind: "door", id: e.camera_id, event: openEvent }]
            : p,
        );
      })
      .catch(() => {});
  }, [openEvent, onOpenEventDone]);

  useEffect(() => {
    if (!openPackage) return;
    setPages([{ kind: "package", id: openPackage }]);
    onOpenPackageDone?.();
  }, [openPackage, onOpenPackageDone]);

  useEffect(() => {
    if (!openDoor) return;
    setPages([{ kind: "door", id: openDoor.camera, talk: openDoor.talk }]);
    onOpenDoorDone?.();
  }, [openDoor, onOpenDoorDone]);

  useEffect(() => {
    if (!notice) return;
    const t = window.setTimeout(() => setNotice(""), NOTICE_MS);
    return () => window.clearTimeout(t);
  }, [notice]);

  // The wall's stills refresh while the wall is what's on screen: not under the Aim sheet
  // (which reads its own camera faster), not on Activity, not with the app in the background.
  const ids = (cameras ?? []).map((c) => c.id).join(",");
  const wallLive = tab === "cameras" && page === null && aimId === null && foreground;
  useEffect(() => {
    if (!wallLive || !ids) return;
    const list = ids.split(",");
    for (const id of list) void refresh(id);
    const t = window.setInterval(() => {
      for (const id of list) void refresh(id);
      void loadLive();
    }, WALL_REFRESH_MS);
    return () => window.clearInterval(t);
  }, [wallLive, ids, refresh, loadLive]);

  // A live cast whose time is up drops off its card without waiting for the next read.
  useEffect(() => {
    if (live.some((l) => Date.parse(l.until) <= now)) {
      setLive((ls) => ls.filter((l) => Date.parse(l.until) > now));
    }
  }, [live, now]);

  async function moreLive(l: CameraLiveCast) {
    try {
      const out = await api.extendCameraLive(l.notice_id, LIVE_MORE_S);
      setNotice(out.live ? "5 more minutes" : "The TV moved on; nothing was added.");
    } catch (e) {
      setNotice(`Couldn't add time: ${errorText(e)}`);
    }
    void loadLive();
  }

  async function stopLive(l: CameraLiveCast) {
    setLive((ls) => ls.filter((x) => x.notice_id !== l.notice_id));
    try {
      await api.stopCameraLive(l.notice_id);
      setNotice(`${l.camera_name} is off the TV`);
    } catch (e) {
      setNotice(`Couldn't stop it: ${errorText(e)}`);
      void loadLive();
    }
  }

  async function refreshAll() {
    await loadCameras(true);
    for (const c of cameras ?? []) void refresh(c.id);
    void loadActivity();
    void loadCounts(filter.camera);
  }

  // Both lists page back together: only the one whose oldest row is the newer is read, so
  // rows from the other never land out of order.
  async function loadOlder() {
    const last = activity?.[activity.length - 1];
    const lastEvent = events[events.length - 1];
    const floor = feedFloor(activity ?? [], more, events, eventsMore);
    const gen = activityGen.current;
    try {
      // Times compare as instants: their text needn't sort (offsets, fraction digits).
      const reaches = (at: string) => floor === null || byTime(at, floor) >= 0;
      if (more && last && (!eventsMore || !lastEvent || reaches(last.created_at))) {
        const rows = await api.cameraActivity({ before: last.created_at, limit: ACTIVITY_PAGE });
        if (gen !== activityGen.current) return;
        setActivity((a) => [...(a ?? []), ...rows]);
        setMore(rows.length === ACTIVITY_PAGE);
      }
      if (eventsMore && lastEvent && reaches(lastEvent.created_at)) {
        const rows = await api.motionEvents({
          before: lastEvent.created_at,
          beforeId: lastEvent.id,
          limit: ACTIVITY_PAGE,
        });
        if (gen !== activityGen.current) return;
        setEvents((e) => [...e, ...rows]);
        setEventsMore(rows.length === ACTIVITY_PAGE);
      }
    } catch (e) {
      if (gen !== activityGen.current) return;
      setNotice(`Couldn't load older: ${errorText(e)}`);
    }
  }

  async function goWatch(c: CameraStatus) {
    if (!c.watch_view) return;
    setGoing(c.id);
    try {
      const out = await api.moveCamera(c.id, { action: "view", view: c.watch_view });
      if (!out.ok) setNotice(out.detail);
      else {
        placed(c.id, { pan_pct: out.pan_pct, tilt_pct: out.tilt_pct, view: out.view });
        void refresh(c.id);
        void loadActivity();
      }
    } catch (e) {
      setNotice(`Couldn't move ${c.name}: ${errorText(e)}`);
    } finally {
      setGoing(null);
    }
  }

  function openPage(next: MotionPage) {
    setAimId(null);
    setMenuId(null);
    setDropped(null);
    setPages((p) => [...p, next]);
  }

  function placed(id: string, at: Partial<CameraStatus>) {
    const retired = cameraReadOut.current;
    cameraReads.current += 1;
    cameraReadOut.current = false;
    setCameras((cs) => cs?.map((c) => (c.id === id ? { ...c, ...at } : c)) ?? cs);
    // The read it retired was still to say which cameras answer: ask again, now after the move.
    if (retired) void loadCameras(true);
  }

  const aimCam = cameras?.find((c) => c.id === aimId) ?? null;
  const castCam = cameras?.find((c) => c.id === castId) ?? null;
  const menuCam = cameras?.find((c) => c.id === menuId) ?? null;
  const pageCam =
    page && page.kind !== "event" && page.kind !== "package"
      ? cameras?.find((c) => c.id === page.id)
      : null;
  // Activity's count is today's looks and moves, and the motion that got past the rules.
  const today =
    (activity ?? []).filter((a) => dayLabel(a.created_at, now) === "Today").length +
    events.filter((e) => e.outcome !== "dropped" && dayLabel(e.created_at, now) === "Today").length;

  const sheets = (
    <>
      {notice && <output className="cam-notice">{notice}</output>}

      {aimCam && (
        <AimSheet
          camera={aimCam}
          checking={unchecked}
          still={stills[aimCam.id] ?? null}
          failed={failed[aimCam.id] ?? null}
          loading={loading.has(aimCam.id)}
          live={foreground}
          now={now}
          onLook={() => void refresh(aimCam.id)}
          onPlaced={(at) => {
            placed(aimCam.id, at);
            void refresh(aimCam.id);
            void loadActivity();
          }}
          onAt={(at) => placed(aimCam.id, at)}
          onCast={() => {
            // Aim closes first: two sheets open at once would both take the one Escape.
            setAimId(null);
            setCastMode("still");
            setCastId(aimCam.id);
          }}
          onNotice={setNotice}
          onClose={() => setAimId(null)}
        />
      )}
      {castCam && (
        <CastSheet
          camera={castCam}
          still={stills[castCam.id] ?? null}
          initialMode={castMode}
          onDone={(words) => {
            setCastId(null);
            if (words) setNotice(words);
            void loadLive();
          }}
        />
      )}
      {menuCam && (
        <CameraMenu
          camera={menuCam}
          settings={detection[menuCam.id] ?? null}
          onPick={(what) => {
            setMenuId(null);
            if (what === "events") {
              setTab("activity");
              setFilter({ camera: menuCam.id, who: "events" });
              void loadCounts(menuCam.id);
            } else openPage({ kind: what, id: menuCam.id });
          }}
          onClose={() => setMenuId(null)}
        />
      )}
      {dropped && (
        <DroppedSheet
          events={dropped}
          onOpen={(e) => openPage({ kind: "event", id: e.id })}
          onZones={(id) => openPage({ kind: "zones", id })}
          onClose={() => setDropped(null)}
        />
      )}
    </>
  );

  if (page) {
    const back = () => setPages((p) => p.slice(0, -1));
    const lookDoor = () => {
      if (pageCam) void refresh(pageCam.id);
    };
    return (
      <main className="screen-body cam-screen">
        {page.kind === "package" ? (
          <PackagePage
            packageId={page.id}
            onBack={back}
            onOpenSession={onOpenSession}
            onAim={(id) => {
              setPages([]);
              setTab("cameras");
              setAimId(id);
            }}
          />
        ) : page.kind === "event" ? (
          <EventPage
            eventId={page.id}
            onBack={back}
            onOpenSession={onOpenSession}
            onAim={(id) => {
              setPages([]);
              setTab("cameras");
              setAimId(id);
            }}
            onZones={(id) => openPage({ kind: "zones", id })}
            onNotice={setNotice}
          />
        ) : !pageCam ? (
          <p className="cam-empty">{cameras === null ? "Loading…" : "That camera is gone."}</p>
        ) : page.kind === "door" ? (
          <DoorPage
            // A page per camera and named talk: its reads and its talk are theirs alone.
            key={`${pageCam.id}:${page.talk ?? ""}`}
            camera={pageCam}
            eventId={page.event ?? null}
            talkId={page.talk ?? null}
            stillUrl={stills[pageCam.id]?.url ?? null}
            onLook={lookDoor}
            onBack={back}
            onNotice={setNotice}
          />
        ) : page.kind === "detection" ? (
          <DetectionPage
            camera={pageCam}
            onBack={back}
            onZones={() => openPage({ kind: "zones", id: pageCam.id })}
            onNotice={setNotice}
            onSettings={(s) => setDetection((d) => ({ ...d, [pageCam.id]: s }))}
            onOpenSettings={onOpenSettings}
          />
        ) : (
          <ZoneEditor
            camera={pageCam}
            stillUrl={stills[pageCam.id]?.url ?? null}
            onLook={() => void refresh(pageCam.id)}
            onGoWatch={() => goWatch(pageCam)}
            onAim={() => {
              setPages([]);
              setAimId(pageCam.id);
            }}
            onBack={back}
            onNotice={setNotice}
          />
        )}
        {sheets}
      </main>
    );
  }

  return (
    <main className="screen-body cam-screen">
      <div className="cam-head">
        <fieldset className="seg-row cam-seg" aria-label="Cameras">
          {(["cameras", "activity", "visitors"] as Tab[]).map((t) => {
            const n = t === "cameras" ? (cameras?.length ?? 0) : t === "activity" ? today : 0;
            return (
              <button
                key={t}
                type="button"
                className={`seg${tab === t ? " seg-on" : ""}`}
                aria-pressed={tab === t}
                onClick={() => {
                  setTab(t);
                  if (t === "activity") {
                    void loadActivity();
                    void loadCounts(filter.camera);
                  }
                }}
              >
                {TAB_LABEL[t]}
                {n > 0 && <span className="seg-n">{n}</span>}
              </button>
            );
          })}
        </fieldset>
        <button
          type="button"
          className="cam-ibtn"
          aria-label="Refresh all"
          onClick={() => void refreshAll()}
        >
          <RefreshIcon size={20} />
        </button>
      </div>

      {tab === "cameras" ? (
        <Wall
          cameras={cameras}
          checking={unchecked}
          loadError={loadError}
          activity={activity ?? []}
          stills={stills}
          failed={failed}
          loading={loading}
          now={now}
          detection={detection}
          going={going}
          onLook={(id) => void refresh(id)}
          onAim={setAimId}
          onCast={(id) => {
            setCastMode("live");
            setCastId(id);
          }}
          live={live}
          onMoreLive={(l) => void moreLive(l)}
          onStopLive={(l) => void stopLive(l)}
          onMenu={setMenuId}
          onGoWatch={(c) => void goWatch(c)}
          onOpenSettings={onOpenSettings}
        />
      ) : tab === "visitors" ? (
        <DoorVisitors onOpenLive={(id) => openPage({ kind: "door", id })} />
      ) : (
        <ActivityTab
          cameras={cameras ?? []}
          rows={activity}
          events={events}
          counts={counts}
          filter={filter}
          onFilter={(f) => {
            if (f.camera !== filter.camera) void loadCounts(f.camera);
            setFilter(f);
          }}
          more={more}
          eventsMore={eventsMore}
          onOlder={() => void loadOlder()}
          now={now}
          onOpen={(a) => {
            const to = opensTo(a);
            if (!to) return;
            if ("session" in to) onOpenSession(to.session);
            else onOpenTasks();
          }}
          onOpenEvent={(e) => openPage({ kind: "event", id: e.id })}
          onOpenDropped={setDropped}
        />
      )}

      {sheets}
    </main>
  );
}

/** What of the wall stays on the device: not a camera's error text, which can name its host. */
export function keptCameras(cs: CameraStatus[]): CameraStatus[] {
  return cs.map((c) => ({ ...c, detail: "" }));
}

function Dot({ online, checking = false }: { online: boolean; checking?: boolean }) {
  // Checking: the wall is the last visit's copy, so whether each camera answers is not known yet.
  return (
    <span
      className={`cam-dot ${checking ? "wait" : online ? "ok" : "off"}`}
      role="img"
      aria-label={checking ? "checking" : online ? "online" : "not answering"}
    />
  );
}

function Picture({
  still,
  failed,
  topRight,
  bottomLeft,
  topLeft,
  label,
}: {
  still: Still | null;
  failed: string | null;
  topRight?: string | null;
  bottomLeft?: string | null;
  topLeft?: string | null;
  label: string;
}) {
  return (
    <div className={`cam-pic${failed && still ? " stale" : ""}`}>
      {still ? (
        <img src={still.url} alt={label} />
      ) : (
        <div className="cam-pic-empty">
          <WebcamIcon size={28} />
          <span>{failed ? "No picture" : "Looking…"}</span>
        </div>
      )}
      {topLeft && <span className="cam-badge tl live">{topLeft}</span>}
      {topRight && <span className="cam-badge tr">{topRight}</span>}
      {bottomLeft && <span className="cam-badge bl cam-mono">{bottomLeft}</span>}
    </div>
  );
}

function posLabel(c: { pan_pct: number | null; tilt_pct: number | null }): string | null {
  if (c.pan_pct === null || c.tilt_pct === null) return null;
  return `pan ${Math.round(c.pan_pct)} · tilt ${Math.round(c.tilt_pct)}`;
}

function Wall({
  cameras,
  loadError,
  activity,
  stills,
  failed,
  loading,
  now,
  detection,
  going,
  onLook,
  onAim,
  onCast,
  live,
  onMoreLive,
  onStopLive,
  onMenu,
  onGoWatch,
  onOpenSettings,
  checking,
}: {
  cameras: CameraStatus[] | null;
  /** The cameras are the last visit's copy: whether each one answers is still being read. */
  checking: boolean;
  loadError: string | null;
  activity: CameraActivity[];
  stills: Record<string, Still>;
  failed: Record<string, string>;
  loading: Set<string>;
  now: number;
  detection: Record<string, DetectionSettings>;
  going: string | null;
  onLook: (id: string) => void;
  onAim: (id: string) => void;
  onCast: (id: string) => void;
  live: CameraLiveCast[];
  onMoreLive: (l: CameraLiveCast) => void;
  onStopLive: (l: CameraLiveCast) => void;
  onMenu: (id: string) => void;
  onGoWatch: (c: CameraStatus) => void;
  onOpenSettings: () => void;
}) {
  const settings = (
    <button type="button" className="cam-settings-link" onClick={onOpenSettings}>
      Add or change a camera in Device settings → Cameras
    </button>
  );
  if (cameras === null) {
    return loadError ? (
      <div className="cam-banner bad">
        <div className="cam-banner-t">Couldn't read the cameras</div>
        <p>{loadError}</p>
      </div>
    ) : (
      <p className="cam-empty">Loading…</p>
    );
  }
  if (cameras.length === 0) {
    return (
      <section className="cam-card cam-none">
        <WebcamIcon size={28} />
        <div className="cam-none-t">No cameras yet</div>
        <p className="cam-muted">Add one in Settings and its picture shows here.</p>
        {settings}
      </section>
    );
  }
  return (
    <>
      {cameras.map((c) => {
        const still = stills[c.id] ?? null;
        const why = failed[c.id] ?? null;
        const line = cardLine(activity, c.id);
        const onTv = live.find((l) => l.camera_id === c.id) ?? null;
        const settings = detection[c.id];
        const away = settings && notWatching(c, settings) && !why;
        return (
          <section key={c.id} className="cam-card" aria-label={c.name}>
            <Picture
              still={still}
              failed={why}
              label={`${c.name}, latest still`}
              topRight={loading.has(c.id) && !still ? null : still ? stillAge(still.at, now) : null}
              bottomLeft={posLabel(c)}
              topLeft={onTv ? "LIVE ON TV" : null}
            />
            <div className="cam-card-foot">
              <div className="cam-grow">
                <div className="cam-name">
                  {c.name} <Dot online={c.online && !why} checking={checking && !why} />
                </div>
                <div className="cam-sub">
                  {onTv ? (
                    liveLine(onTv, now)
                  ) : (!c.online && !checking) || why ? (
                    <span className="cam-warn">Not answering · {why || c.detail}</span>
                  ) : (
                    (line ?? (c.view ? `At ${c.view}` : "\u00a0"))
                  )}
                </div>
              </div>
              {onTv ? (
                <>
                  <button type="button" className="cam-btn" onClick={() => onMoreLive(onTv)}>
                    +5 min
                  </button>
                  <button
                    type="button"
                    className="cam-btn"
                    aria-label={`Stop ${c.name} on the TV`}
                    onClick={() => onStopLive(onTv)}
                  >
                    Stop
                  </button>
                </>
              ) : (
                <>
                  <button
                    type="button"
                    className="cam-ibtn"
                    aria-label={`Look again through ${c.name}`}
                    disabled={loading.has(c.id)}
                    onClick={() => onLook(c.id)}
                  >
                    <RefreshIcon size={20} />
                  </button>
                  <button
                    type="button"
                    className="cam-ibtn"
                    aria-label={`Aim ${c.name}`}
                    onClick={() => onAim(c.id)}
                  >
                    <MoveIcon size={20} />
                  </button>
                  <button
                    type="button"
                    className="cam-ibtn"
                    aria-label={`Cast ${c.name}`}
                    onClick={() => onCast(c.id)}
                  >
                    <CastIcon size={20} />
                  </button>
                </>
              )}
              <button
                type="button"
                className="cam-ibtn"
                aria-label={`More for ${c.name}`}
                onClick={() => onMenu(c.id)}
              >
                <MoreIcon size={20} />
              </button>
            </div>
            {away && settings && (
              <NotWatching
                line={`At ${c.view ?? `pan ${Math.round(c.pan_pct ?? 0)}`}, so alerts are paused. ${backLine(c, settings, activity, now)}.`}
                going={going === c.id}
                onGoBack={() => onGoWatch(c)}
              />
            )}
          </section>
        );
      })}
      {settings}
    </>
  );
}

const WHO_CHIPS: { who: Who; label: string }[] = [
  { who: "jerv", label: "jerv" },
  { who: "task", label: "Tasks" },
  { who: "you", label: "You" },
];

function WhoIcon({ who }: { who: Who }) {
  if (who === "task") return <ClockIcon size={14} />;
  if (who === "you") return <UserIcon size={14} />;
  return <BotIcon size={14} />;
}

// Activity is the camera log (looks and moves) and motion events, merged by time. Dropped
// motion next to each other folds into one row; the Events chip shows motion alone, a who chip
// the log alone, and today's counts head the list whenever motion is in it.
function ActivityTab({
  cameras,
  rows,
  events,
  counts,
  filter,
  onFilter,
  more,
  eventsMore,
  onOlder,
  now,
  onOpen,
  onOpenEvent,
  onOpenDropped,
}: {
  cameras: CameraStatus[];
  rows: CameraActivity[] | null;
  events: MotionEvent[];
  counts: MotionCounts | null;
  filter: ActivityFilter;
  onFilter: (f: ActivityFilter) => void;
  more: boolean;
  eventsMore: boolean;
  onOlder: () => void;
  now: number;
  onOpen: (a: CameraActivity) => void;
  onOpenEvent: (e: MotionEvent) => void;
  onOpenDropped: (events: MotionEvent[]) => void;
}) {
  const withEvents = filter.who === null || filter.who === "events";
  const floor = feedFloor(rows ?? [], more, events, eventsMore);
  const kept = <T extends { created_at: string }>(list: readonly T[]) =>
    floor === null ? list : list.filter((r) => byTime(r.created_at, floor) >= 0);
  const shownRows = kept(filterActivity(rows ?? [], filter));
  const shownEvents = withEvents
    ? kept(events.filter((e) => filter.camera === null || e.camera_id === filter.camera))
    : [];
  const feed = buildFeed(shownRows, shownEvents, now);
  const all = filter.camera === null && filter.who === null;
  const chip = (key: string, label: React.ReactNode, on: boolean, next: ActivityFilter) => (
    <button
      key={key}
      type="button"
      className={`cam-chip${on ? " on" : ""}`}
      aria-pressed={on}
      onClick={() => onFilter(next)}
    >
      {label}
    </button>
  );
  return (
    <>
      <div className="cam-chips" role="toolbar" aria-label="Filter activity">
        {chip("all", "All", all, NO_FILTER)}
        {cameras.map((c) =>
          chip(c.id, c.name, filter.camera === c.id, {
            ...filter,
            camera: filter.camera === c.id ? null : c.id,
          }),
        )}
        {chip(
          "events",
          <>
            <ZapIcon size={14} />
            Events
          </>,
          filter.who === "events",
          { ...filter, who: filter.who === "events" ? null : "events" },
        )}
        {WHO_CHIPS.map(({ who, label }) =>
          chip(who, label, filter.who === who, {
            ...filter,
            who: filter.who === who ? null : who,
          }),
        )}
      </div>
      {withEvents && counts && <CountsStrip counts={todayCounts(counts, now)} />}
      {rows === null ? (
        <p className="cam-empty">Loading…</p>
      ) : feed.length === 0 ? (
        <p className="cam-empty">
          {rows.length === 0 && events.length === 0
            ? "Nothing yet. When jerv, a task or you look or move a camera, or a camera sees motion, it shows here."
            : "Nothing matches."}
        </p>
      ) : (
        feed.map((g) => (
          <section key={g.day} className="cam-day">
            <h3 className="cam-sec">{g.day}</h3>
            <div className="cam-card cam-list">
              {g.items.map((item) =>
                item.kind === "activity" ? (
                  <ActivityRow key={item.key} a={item.a} onOpen={onOpen} />
                ) : item.kind === "event" ? (
                  <MotionRow key={item.key} e={item.e} onOpen={onOpenEvent} />
                ) : (
                  <DroppedRow key={item.key} events={item.events} onOpen={onOpenDropped} />
                ),
              )}
            </div>
          </section>
        ))
      )}
      {(more || eventsMore) && (
        <button type="button" className="cam-btn block" onClick={onOlder}>
          Show older
        </button>
      )}
    </>
  );
}

type MenuPick = "detection" | "zones" | "events" | "door";

/** The card's ⋯: the camera's motion pages. */
function CameraMenu({
  camera,
  settings,
  onPick,
  onClose,
}: {
  camera: CameraStatus;
  settings: DetectionSettings | null;
  onPick: (what: MenuPick) => void;
  onClose: () => void;
}) {
  const items: { what: MenuPick; label: string; sub: string; icon: React.ReactNode }[] = [
    {
      what: "detection",
      label: "Detection settings",
      sub: settings ? (settings.enabled ? "On" : "Off") : "Motion alerts, quiet hours, limits",
      icon: <SlidersIcon size={20} />,
    },
    {
      what: "zones",
      label: "Zones",
      sub: camera.watch_view ? `Drawn on ${camera.watch_view}` : "Needs a watch view first",
      icon: <EyeIcon size={20} />,
    },
    {
      what: "events",
      label: "Motion events",
      sub: `What ${camera.name} noticed`,
      icon: <ZapIcon size={20} />,
    },
    {
      what: "door",
      label: "Talk through it",
      sub: "Jerv or you, through its speaker",
      icon: <MicIcon size={20} />,
    },
  ];
  return (
    <Sheet title={camera.name} onClose={onClose}>
      <div className="cam-card cam-list">
        {items.map((i) => (
          <button key={i.what} type="button" className="cam-tv" onClick={() => onPick(i.what)}>
            <span className="cam-menu-ico" aria-hidden="true">
              {i.icon}
            </span>
            <span className="cam-grow">
              <span className="cam-tv-name">{i.label}</span>
              <span className="cam-faint">{i.sub}</span>
            </span>
            <ChevronRightIcon size={18} />
          </button>
        ))}
      </div>
    </Sheet>
  );
}

/** The still a look took, or a dashed box with the kind's glyph when there is none (a move,
 *  a failed look) or it didn't load (stills are reaped with their chats). */
function Thumb({ a }: { a: CameraActivity }) {
  const [broken, setBroken] = useState(false);
  if (a.image_id && !broken) {
    return (
      <img
        className="cam-thumb"
        src={generatedImageThumbUrl(a.image_id)}
        alt=""
        loading="lazy"
        onError={() => setBroken(true)}
      />
    );
  }
  return (
    <span className="cam-thumb none" aria-hidden="true">
      {a.kind === "move" ? (
        <MoveIcon size={18} />
      ) : a.kind === "cast" ? (
        <CastIcon size={18} />
      ) : (
        <EyeIcon size={18} />
      )}
    </span>
  );
}

function ActivityRow({ a, onOpen }: { a: CameraActivity; onOpen: (a: CameraActivity) => void }) {
  const { verb, rest } = activityTitle(a);
  const who = whoOf(a);
  const opens = opensTo(a) !== null;
  const body = (
    <>
      <Thumb a={a} />
      <span className="cam-grow">
        <span className={`cam-row-t${a.ok ? "" : " bad"}`}>
          <b>{verb}</b> {rest}
        </span>
        <span className="cam-row-s">
          <span className={`cam-who ${who}`}>
            <WhoIcon who={who} />
            {whoLabel(a)}
          </span>
          <span className="cam-ell">{activitySub(a)}</span>
        </span>
      </span>
      {opens && (
        <span className="cam-chev" aria-hidden="true">
          <ChevronRightIcon size={18} />
        </span>
      )}
    </>
  );
  return opens ? (
    <button type="button" className="cam-row" onClick={() => onOpen(a)}>
      {body}
    </button>
  ) : (
    <div className="cam-row">{body}</div>
  );
}

function Axis({
  label,
  value,
  was,
}: {
  label: string;
  value: number | null;
  was: number | null;
}) {
  return (
    <div className="cam-axis-row">
      <span className="cam-axis-l">{label}</span>
      <span
        className="cam-axis"
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value ?? undefined}
        aria-valuetext={value === null ? "unknown" : undefined}
      >
        {was !== null && was !== value && <em style={{ left: `${was}%` }} />}
        {value !== null && <i style={{ left: `${value}%` }} />}
      </span>
      <span className="cam-axis-v cam-mono">{value === null ? "—" : Math.round(value)}</span>
    </div>
  );
}

function AimSheet({
  camera,
  still,
  failed,
  loading,
  live,
  now,
  onLook,
  onPlaced,
  onAt,
  onCast,
  onNotice,
  onClose,
  checking,
}: {
  /** The wall is still the last visit's copy: whether this camera answers is being read. */
  checking: boolean;
  camera: CameraStatus;
  still: Still | null;
  failed: string | null;
  loading: boolean;
  live: boolean;
  now: number;
  onLook: () => void;
  onPlaced: (at: Partial<CameraStatus>) => void;
  /** Where the camera is now, with no move to show for it: no new still, no activity. */
  onAt: (at: Partial<CameraStatus>) => void;
  onCast: () => void;
  onNotice: (words: string) => void;
  onClose: () => void;
}) {
  const [step, setStep] = useState<Step>(STEP_DEFAULT);
  const [moving, setMoving] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  // Where the camera was before the last move: the amber tick on each bar.
  const [was, setWas] = useState<{ pan: number | null; tilt: number | null } | null>(null);
  const [views, setViews] = useState<CameraView[] | null>(null);

  const id = camera.id;
  // The parent hands a fresh arrow each render; the timer reads the latest through a ref so
  // it is armed once per camera, not re-armed (and re-fired) on every repaint.
  const look = useRef(onLook);
  look.current = onLook;
  useEffect(() => {
    if (!live || !id) return;
    look.current();
    const t = window.setInterval(() => look.current(), AIM_REFRESH_MS);
    return () => window.clearInterval(t);
  }, [live, id]);

  const loadViews = useCallback(async () => {
    try {
      setViews(await api.cameraViews(id));
    } catch {
      setViews((v) => v ?? []);
    }
  }, [id]);
  useEffect(() => {
    void loadViews();
  }, [loadViews]);

  async function move(body: Parameters<typeof api.moveCamera>[1]) {
    if (moving) return;
    setMoving(true);
    setRefusal(null);
    const before = { pan: camera.pan_pct, tilt: camera.tilt_pct };
    try {
      const out = await api.moveCamera(id, body);
      if (!out.ok) {
        setRefusal(out.detail);
        // A refusal at an end still says where the camera stands; the bars should agree.
        if (out.pan_pct !== null && out.tilt_pct !== null) {
          onAt({ pan_pct: out.pan_pct, tilt_pct: out.tilt_pct });
        }
        return;
      }
      setWas(before);
      onPlaced({ pan_pct: out.pan_pct, tilt_pct: out.tilt_pct, view: out.view, online: true });
    } catch (e) {
      setRefusal(e instanceof ApiError ? e.message : errorText(e));
    } finally {
      setMoving(false);
    }
  }

  const nudge = (direction: CameraDirection) =>
    void move({ action: "nudge", direction, amount_pct: step });

  return (
    <Sheet title={camera.name} onClose={onClose}>
      <div className="cam-aim">
        <p className="cam-aim-sub">
          <Dot online={camera.online && !failed} checking={checking && !failed} />
          {failed ? `Not answering · ${failed}` : "still every 3 s while open"}
        </p>
        <Picture
          still={still}
          failed={failed}
          label={`${camera.name}, live still`}
          topRight={moving ? "moving…" : null}
          bottomLeft={still ? stillAge(still.at, now) : loading ? "…" : null}
        />
        <div className="cam-axes">
          <Axis label="Pan" value={camera.pan_pct} was={was?.pan ?? null} />
          <Axis label="Tilt" value={camera.tilt_pct} was={was?.tilt ?? null} />
        </div>
        <div className="cam-aim-row">
          <div className="cam-dpad">
            <button
              type="button"
              className="a u"
              aria-label="Up"
              disabled={moving}
              onClick={() => nudge("up")}
            >
              <ChevronUpIcon size={22} />
            </button>
            <button
              type="button"
              className="a l"
              aria-label="Left"
              disabled={moving}
              onClick={() => nudge("left")}
            >
              <ChevronLeftIcon size={22} />
            </button>
            <button
              type="button"
              className="h"
              aria-label="Home"
              disabled={moving}
              onClick={() => void move({ action: "home" })}
            >
              <HomeIcon size={20} />
            </button>
            <button
              type="button"
              className="a r"
              aria-label="Right"
              disabled={moving}
              onClick={() => nudge("right")}
            >
              <ChevronRightIcon size={22} />
            </button>
            <button
              type="button"
              className="a d"
              aria-label="Down"
              disabled={moving}
              onClick={() => nudge("down")}
            >
              <ChevronDownIcon size={22} />
            </button>
          </div>
          <div className="cam-aim-side">
            <span className="cam-label">Step</span>
            <PickOne
              label="Step"
              className="cam-pick"
              options={STEPS.map((s) => ({ key: String(s), label: `${s}%` }))}
              value={String(step)}
              onPick={(k) => setStep(Number(k) as typeof step)}
            />
            <button type="button" className="cam-btn" disabled={loading} onClick={onLook}>
              <RefreshIcon size={18} />
              Look again
            </button>
            <button type="button" className="cam-btn" disabled={!still} onClick={onCast}>
              <CastIcon size={18} />
              Cast still
            </button>
          </div>
        </div>
        {refusal && <p className="cam-warn cam-refusal">{refusal}</p>}
        <SavedViews
          camera={camera}
          views={views}
          moving={moving}
          onGo={(name) => void move({ action: "view", view: name })}
          onChanged={(at) => {
            void loadViews();
            if (at) onAt(at);
          }}
          onNotice={onNotice}
        />
      </div>
    </Sheet>
  );
}

type ViewEdit = { kind: "save"; name: string } | { kind: "rename"; id: string; name: string };

function SavedViews({
  camera,
  views,
  moving,
  onGo,
  onChanged,
  onNotice,
}: {
  camera: CameraStatus;
  views: CameraView[] | null;
  moving: boolean;
  onGo: (name: string) => void;
  /** The views changed; `at` is what that changes on the camera's own row (the view it is
   *  at, its watch view), so the highlighted chip follows without a camera round trip. */
  onChanged: (at: Partial<CameraStatus> | null) => void;
  onNotice: (words: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<ViewEdit | null>(null);
  const [arming, setArming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function act<T>(
    run: () => Promise<T>,
    done: string,
    at: (out: T) => Partial<CameraStatus> | null = () => null,
  ) {
    setBusy(true);
    try {
      const out = await run();
      onNotice(done);
      setDraft(null);
      setArming(null);
      onChanged(at(out));
    } catch (e) {
      onNotice(e instanceof ApiError ? e.message : `Couldn't save: ${errorText(e)}`);
    } finally {
      setBusy(false);
    }
  }

  function submit() {
    if (!draft) return;
    const name = draft.name.trim();
    if (!name) return;
    if (draft.kind === "save") {
      // A view saved with no pan or tilt is where the camera points, so it is at it now.
      void act(
        () => api.createCameraView(camera.id, { name }),
        `Saved ${name}`,
        (v) => ({ view: v.name }),
      );
    } else {
      const id = draft.id;
      const was = views?.find((v) => v.id === id)?.name ?? null;
      void act(
        () => api.updateCameraView(camera.id, id, { name }),
        `Renamed to ${name}`,
        (v) => renamed(was, v.name),
      );
    }
  }

  function renamed(was: string | null, now: string | null): Partial<CameraStatus> {
    const at: Partial<CameraStatus> = {};
    if (was !== null && camera.view === was) at.view = now;
    if (was !== null && camera.watch_view === was) at.watch_view = now;
    return at;
  }

  const field = draft && (
    <form
      className="cam-view-form"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <input
        className="cam-input"
        aria-label={draft.kind === "save" ? "Name this view" : "New name"}
        placeholder={draft.kind === "save" ? "Name this view" : "New name"}
        value={draft.name}
        maxLength={64}
        // biome-ignore lint/a11y/noAutofocus: the field is what the tap that opened it asked for.
        autoFocus
        onChange={(e) => setDraft({ ...draft, name: e.target.value })}
      />
      <button type="submit" className="cam-btn pri" disabled={busy || !draft.name.trim()}>
        {draft.kind === "save" ? "Save" : "Rename"}
      </button>
      <button type="button" className="cam-btn ghost" onClick={() => setDraft(null)}>
        Cancel
      </button>
    </form>
  );

  return (
    <section className="cam-views" aria-label="Saved views">
      <div className="cam-views-head">
        <span className="cam-label">Saved views</span>
        {views && views.length > 0 && (
          <button
            type="button"
            className="cam-text-btn"
            onClick={() => {
              setEditing(!editing);
              setDraft(null);
              setArming(null);
            }}
          >
            {editing ? "Done" : "Edit"}
          </button>
        )}
      </div>
      {views === null ? (
        <p className="cam-faint">Loading…</p>
      ) : editing ? (
        <div className="cam-card cam-list">
          {views.map((v) => (
            <div key={v.id} className="cam-view-row">
              <span className="cam-grow">
                <span className="cam-view-name">{v.name}</span>
                <span className="cam-faint cam-mono">
                  pan {Math.round(v.pan_pct)} · tilt {Math.round(v.tilt_pct)}
                </span>
              </span>
              <button
                type="button"
                className={`cam-watch${v.is_watch ? " on" : ""}`}
                aria-pressed={v.is_watch}
                disabled={busy}
                onClick={() =>
                  void act(
                    () => api.updateCameraView(camera.id, v.id, { watch: !v.is_watch }),
                    v.is_watch
                      ? `${v.name} is no longer the watch view`
                      : `${v.name} is the watch view`,
                    (out) => ({ watch_view: out.is_watch ? out.name : null }),
                  )
                }
              >
                <EyeIcon size={16} />
                Watch
              </button>
              <button
                type="button"
                className="cam-ibtn"
                aria-label={`Rename ${v.name}`}
                onClick={() => setDraft({ kind: "rename", id: v.id, name: v.name })}
              >
                <PencilIcon size={18} />
              </button>
              <button
                type="button"
                className={`cam-ibtn${arming === v.id ? " danger" : ""}`}
                aria-label={arming === v.id ? `Really delete ${v.name}` : `Delete ${v.name}`}
                disabled={busy}
                onClick={() =>
                  arming === v.id
                    ? void act(
                        () => api.deleteCameraView(camera.id, v.id),
                        `Deleted ${v.name}`,
                        () => renamed(v.name, null),
                      )
                    : setArming(v.id)
                }
              >
                {arming === v.id ? <CheckIcon size={18} /> : <TrashIcon size={18} />}
              </button>
            </div>
          ))}
        </div>
      ) : (
        <div className="cam-chips wrap">
          {views.map((v) => (
            <button
              key={v.id}
              type="button"
              className={`cam-chip${camera.view === v.name ? " on" : ""}`}
              aria-pressed={camera.view === v.name}
              disabled={moving}
              onClick={() => onGo(v.name)}
            >
              <PlaceIcon size={14} />
              {v.name}
              {v.is_watch && (
                <span className="cam-chip-mark" role="img" aria-label="watch view">
                  <EyeIcon size={13} />
                </span>
              )}
            </button>
          ))}
          {!draft && (
            <button
              type="button"
              className="cam-chip add"
              disabled={moving}
              onClick={() => setDraft({ kind: "save", name: "" })}
            >
              + Save here
            </button>
          )}
        </div>
      )}
      {field}
      {editing && arming && <p className="cam-faint">Tap the check to delete it.</p>}
    </section>
  );
}

const CAST_REFUSALS: Record<string, string> = {
  no_tvs: "Pick at least one TV.",
  bad_picture: "The TVs couldn't read that still.",
  picture_too_big: "That still is too big to send.",
};

/** A live cast's words for the notice line: where it went live, or why it went nowhere. */
function liveWords(out: { tvs: { name: string; outcome: string; why: string }[] }): string {
  const up = out.tvs.filter((t) => t.outcome === "shown" || t.outcome === "woke");
  if (up.length === 1) return `Live on ${up[0]?.name}`;
  if (up.length > 1) return `Live on ${up.length} TVs`;
  const first = out.tvs[0];
  return first ? `${first.name} didn't take it: ${first.why || first.outcome}` : "Not cast";
}

type CastMode = "live" | "still";

/** The Cast screen's TV pick for one camera: live (the box relays the camera's own stream to
 *  each TV, a few seconds behind) or its still (drawn whole with the camera's name under it,
 *  the box's "picture" layout). Either way the box re-checks each TV as it casts, as Cast
 *  does. */
function CastSheet({
  camera,
  still,
  initialMode,
  onDone,
}: {
  camera: CameraStatus;
  still: Still | null;
  initialMode: CastMode;
  onDone: (words: string | null) => void;
}) {
  const [mode, setMode] = useState<CastMode>(initialMode);
  const [liveSeconds, setLiveSeconds] = useState<number>(300);
  const [tvs, setTvs] = useState<CastTv[] | null>(null);
  const [tvError, setTvError] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [seconds, setSeconds] = useState<number>(30);
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let stale = false;
    api
      .castTvs()
      .then((out) => {
        if (stale) return;
        setTvs(out.tvs);
        setPicked(new Set(out.tvs.filter((t) => t.castable).map((t) => t.id)));
      })
      .catch((e) => {
        if (stale) return;
        setTvs([]);
        setTvError(
          e instanceof ApiError && (e.status === 502 || e.status === 503)
            ? "The box can't reach its TV finder right now."
            : "Couldn't read the TVs.",
        );
      });
    return () => {
      stale = true;
    };
  }, []);

  const targets = (tvs ?? []).filter((t) => picked.has(t.id));

  async function send() {
    setSending(true);
    setProblem(null);
    try {
      if (mode === "live") {
        const out = await api.castCameraLive(camera.id, {
          tv_ids: targets.map((t) => t.id),
          seconds: liveSeconds,
        });
        onDone(liveWords(out));
        return;
      }
      if (!still) return;
      const out = await api.castSend({
        tv_ids: targets.map((t) => t.id),
        title: `${camera.name} · ${clock(new Date(still.at).toISOString())}`,
        picture_b64: await blobBase64(still.blob),
        seconds,
      });
      if ("sent" in out) onDone(resultTitle(out.sent));
      else
        setProblem(CAST_REFUSALS[out.refused.reason] ?? `The box said no (${out.refused.reason}).`);
    } catch (e) {
      setProblem(
        e instanceof ApiError && (e.status === 502 || e.status === 503)
          ? "The box can't reach the TVs right now."
          : "That didn't send. Try again.",
      );
    } finally {
      setSending(false);
    }
  }

  const verb = mode === "live" ? "Cast live to" : "Cast to";
  const goLabel =
    targets.length === 1
      ? `${verb} ${targets[0]?.name}`
      : targets.length > 1
        ? `${verb} ${targets.length} TVs`
        : "Pick a TV";

  return (
    <Sheet title={`Cast ${camera.name}`} onClose={() => onDone(null)}>
      <div className="cam-cast">
        <PickOne
          label="What to cast"
          className="cam-pick"
          options={[
            {
              key: "live",
              label: (
                <>
                  <span className="cam-live-dot" aria-hidden="true" /> Live
                </>
              ),
            },
            { key: "still", label: "Still", disabled: !still },
          ]}
          value={mode}
          onPick={setMode}
        />
        {tvs === null ? (
          <p className="cam-faint">Finding the TVs…</p>
        ) : tvs.length === 0 ? (
          <p className="cam-muted">{tvError ?? "No TVs found on the house network."}</p>
        ) : (
          <div className="cam-card cam-list">
            {tvs.map((tv) => {
              const w = tvWords(tv);
              const on = picked.has(tv.id);
              return (
                <button
                  key={tv.id}
                  type="button"
                  className="cam-tv"
                  aria-pressed={on}
                  onClick={() =>
                    setPicked((p) => {
                      const next = new Set(p);
                      if (on) next.delete(tv.id);
                      else next.add(tv.id);
                      return next;
                    })
                  }
                >
                  <span className={`cam-check${on ? " on" : ""}`} aria-hidden="true">
                    {on && <CheckIcon size={14} />}
                  </span>
                  <span className="cam-grow">
                    <span className="cam-tv-name">{tv.name}</span>
                    <span className="cam-faint">{w.sub}</span>
                  </span>
                  <span className={`cam-tag ${w.tone}`}>{w.label}</span>
                </button>
              );
            })}
          </div>
        )}
        {mode === "live" ? (
          <>
            <PickOne
              label="Live for"
              className="cam-pick"
              options={LIVE_SECONDS.map((s) => ({ key: String(s), label: liveSecondsLabel(s) }))}
              value={String(liveSeconds)}
              onPick={(k) => setLiveSeconds(Number(k) as typeof liveSeconds)}
            />
            <p className="cam-faint">The TV runs a few seconds behind the camera.</p>
          </>
        ) : (
          <PickOne
            label="On screen for"
            className="cam-pick"
            options={CAST_SECONDS.map((s) => ({ key: String(s), label: secondsLabel(s) }))}
            value={String(seconds)}
            onPick={(k) => setSeconds(Number(k) as typeof seconds)}
          />
        )}
        {problem && <p className="cam-warn">{problem}</p>}
        <button
          type="button"
          className="cam-btn pri block"
          disabled={sending || targets.length === 0}
          onClick={() => void send()}
        >
          <CastIcon size={18} />
          {sending ? "Casting…" : goLabel}
        </button>
      </div>
    </Sheet>
  );
}
