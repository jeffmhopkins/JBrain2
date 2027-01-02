// The tool-view component registry: a fixed map from a `view` name to a
// first-party React component, and <ToolView> which renders the named component
// from a ViewPayload — or NOTHING if the name is unknown. This is invariant #1/#9
// (DESIGN.md "Agent tool views"): model output never authors markup; it only
// selects a registered component and fills its data-only slots. Adding a
// component is a deliberate change here, like adding a tool.

import {
  Fragment,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ApiError,
  type MetricPoint,
  type PlanOut,
  type PlanProgress,
  type PlanResult,
  type PlanTask,
  api,
  attachmentUrl,
  chatAttachmentThumbUrl,
  chatAttachmentUrl,
  generatedImageSmallUrl,
  generatedImageSourceUrl,
  generatedImageUrl,
  keptFileUrl,
} from "../../api/client";
import { TakeControlButton } from "../../coder/JervDesktopSheet";
import { AudioTranscript, transcriptWords } from "../../components/AudioTranscript";
import {
  type ChartPoint,
  InteractiveChart,
  type PointFlag,
} from "../../components/InteractiveChart";
import { PickOne } from "../../components/PickOne";
import { TaskStatus } from "../../components/TaskStatus";
import { TimeSeriesPlot } from "../../components/TimeSeriesPlot";
import { VideoAnalysis, type VideoFrame } from "../../components/VideoAnalysis";
import { bucketWidth, serverMetricSeries } from "../../components/serverMetricSeries";
import { safeHref } from "../../safeHref";
import { MAP_CREDIT } from "../../screens/tileScheme";
import { ChatMessageCard, ChatQuestionCard } from "../ChatMessage";
import { CoderAskCard } from "../CoderAskCard";
import { DeepestRunCard } from "../DeepResearchProgress";
import { FutureTaskCard } from "../FutureTasks";
import { HealthStatsAsk } from "../HealthStats";
import { LocationAccessAsk } from "../LocationAccess";
import { MealCard } from "../MealCard";
import { PastChatsAsk, PastChatsFound } from "../PastChats";
import { ReportPlayer, type ReportReadAloud } from "../ReportPlayer";
import { SharedPadReceipt } from "../SharedPads";
import { SleepChatCard } from "../SleepChatCard";
import { WatchReceiptCard } from "../WatchReceipt";
import { WidgetApprovalCard } from "../WidgetApproval";
import { WidgetCardView } from "../WidgetCard";
import { WidgetLibrarySaveCard } from "../WidgetLibrarySave";
import { WidgetScheduleAskCard } from "../WidgetScheduleAsk";
import { type CiteTarget, Markdown } from "../markdown";
import { SHARE_WITHHELD_VIEWS, ShareModeContext } from "../shareMode";
import type { ToolActivity } from "../transcript";
import type { CitationRef, ViewPayload } from "../types";
import { Lightbox } from "./Lightbox";
import { BrowseTrace } from "./browseTrace";
import { CodeRun } from "./codeRun";
import { DiffView } from "./diffView";
import { DocumentCard } from "./documentCard";
import { setEditViewMode, useEditViewMode } from "./editViewMode";
import {
  type HuGeoPoint,
  type HuMapData,
  type HuTrackPointGeo,
  renderHurricaneMap,
} from "./hurricaneMap";
import {
  type LiveList,
  getLiveList,
  loadLiveList,
  seedLiveList,
  subscribeLiveLists,
  toggleLiveItem,
} from "./liveList";
import { type InlineMapHandle, type TrailLegData, renderPlace, renderTrail } from "./locationMap";
import { MinecraftMapCard } from "./minecraftMapCard";
import { GeneratedMusicCard } from "./musicCard";
import { NarrationCard } from "./narrationCard";
import { NavigationCard } from "./navigationCard";
import { PdfCard } from "./pdfCard";
import {
  PronunciationPickerCard,
  PronunciationRemovedCard,
  PronunciationSavedCard,
} from "./pronunciationCard";
import { PuppetCastCard, PuppetDraftCard } from "./puppetCard";
import { SavedFileCard } from "./savedFileCard";
import { GeneratedVideoCard } from "./videoCard";

export interface ViewProps {
  data: Record<string, unknown>;
  refs: CitationRef[];
  /** Open an agent session by id — used by the sub-agent synthesis card to deep-link
   * each child row to its own session. Most views ignore it. */
  onOpenSession?: ((sessionId: string) => void) | undefined;
  /** A deferred tool call finished — the task_status card calls this once (with the
   * server-authored result report) so the controller sends the auto-resume turn. Only
   * the task_status view uses it (DEFERRED_TOOL_CALLS_PLAN.md P3). */
  onDeferredComplete?: ((resumeMessage: string) => void) | undefined;
  /** An in-card owner action changed the plan (approve/edit/stop/continue) — the
   * plan_card calls this so the surface refreshes the session list, keeping the
   * out-of-card plan_status surfaces (composer pill + Chats badge) in sync. Only the
   * plan_card view uses it (JERV_PLANNING_TOOL_PLAN.md). */
  onPlanChanged?: (() => void) | undefined;
  /** Read-aloud (TTS) control, present only when read-aloud is on and an engine can
   * speak. A view that renders its own long text (the deep-research report) uses it for
   * its drive-mode player, under a key distinct from the turn's own so the two don't
   * fight. Absent = no play control. */
  readAloud?: ReportReadAloud | undefined;
}

// Tone/flag is an enum, never a color (DESIGN.md): the component maps it to a
// class so the theme owns the palette.
type Tone = "neutral" | "good" | "warn" | "bad";
const TONES = new Set<Tone>(["neutral", "good", "warn", "bad"]);
function toneOf(value: unknown): Tone {
  return typeof value === "string" && TONES.has(value as Tone) ? (value as Tone) : "neutral";
}

function asStrings(value: unknown): string[] {
  return Array.isArray(value) ? value.map(String) : [];
}

/** A simple labeled figure: `{label, value, unit?, tone?}`. */
function StatBlock({ data }: ViewProps): ReactNode {
  const unit = typeof data.unit === "string" ? data.unit : "";
  return (
    <div className={`tv-stat tone-${toneOf(data.tone)}`}>
      <div className="tv-stat-value">
        {String(data.value ?? "")}
        {unit && <span className="tv-stat-unit">{unit}</span>}
      </div>
      <div className="tv-stat-label">{String(data.label ?? "")}</div>
    </div>
  );
}

/** A read-only grid: `{columns: string[], rows: string[][]}`. */
function DataTable({ data }: ViewProps): ReactNode {
  const columns = asStrings(data.columns);
  const rows = Array.isArray(data.rows) ? data.rows : [];
  return (
    <table className="tv-table">
      {columns.length > 0 && (
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c}>{c}</th>
            ))}
          </tr>
        </thead>
      )}
      <tbody>
        {rows.map((row, r) => (
          // Rows are positional data with no stable id; index is the only key.
          // biome-ignore lint/suspicious/noArrayIndexKey: positional table rows
          <tr key={r}>
            {asStrings(row).map((cell, c) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: positional cells
              <td key={c}>{cell}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

interface ChecklistItem {
  id: string;
  body: string;
  checked: boolean;
}

function asItems(value: unknown): ChecklistItem[] {
  if (!Array.isArray(value)) return [];
  return value.map((it) => {
    const o = (it ?? {}) as Record<string, unknown>;
    return { id: String(o.id ?? ""), body: String(o.body ?? ""), checked: Boolean(o.checked) };
  });
}

/** The owner's checklist: `{list_id, title, items: [{id, body, checked}]}` —
 * full-bleed rows (DESIGN.md "Lists"). Reads LIVE list state from the shared
 * store keyed on `list_id`, so an older card and a newer one of the same list
 * always agree, and a checkbox tap (here, in another card, or after the agent
 * edits it) reflects everywhere. Optimistic, reverting if the write fails. */
function ListCard({ data }: ViewProps): ReactNode {
  const listId = String(data.list_id ?? "");
  const fallback: LiveList = {
    title: String(data.title ?? "List"),
    domain: String(data.domain ?? "general"),
    items: asItems(data.items),
  };
  const [live, setLive] = useState<LiveList>(() => getLiveList(listId) ?? fallback);

  // Keyed on the list id only: the payload `fallback` seeds the store the first
  // time and is otherwise stable, so it's deliberately out of the dep array.
  // biome-ignore lint/correctness/useExhaustiveDependencies: payload-derived seed, id-keyed
  useEffect(() => {
    if (!listId) return;
    seedLiveList(listId, fallback);
    const got = getLiveList(listId);
    if (got) setLive(got);
    const unsub = subscribeLiveLists(() => {
      const next = getLiveList(listId);
      if (next) setLive(next);
    });
    void loadLiveList(listId); // pull the current state → emits → setLive
    return unsub;
  }, [listId]);

  const items = live.items;

  function toggle(target: ChecklistItem): void {
    if (listId) {
      toggleLiveItem(listId, target.id, !target.checked);
      return;
    }
    // No list id (shouldn't happen for a real list_card) — local-only.
    setLive((l) => ({
      ...l,
      items: l.items.map((x) => (x.id === target.id ? { ...x, checked: !target.checked } : x)),
    }));
  }

  return (
    <div className="tv-list">
      <div className="tv-list-head">{live.title}</div>
      <ul className="tv-list-items">
        {items.map((it, i) => (
          // Item ids are stable; the index only backs the rare empty-id row.
          <li key={it.id || i} className={`tv-list-row${it.checked ? " checked" : ""}`}>
            <button
              type="button"
              className="tv-list-check"
              aria-pressed={it.checked}
              aria-label={`${it.checked ? "Uncheck" : "Check"} ${it.body}`}
              onClick={() => toggle(it)}
            >
              <span className="tv-list-box" aria-hidden="true" />
            </button>
            <span className="tv-list-body">{it.body}</span>
          </li>
        ))}
        {items.length === 0 && <li className="tv-list-empty">empty</li>}
      </ul>
    </div>
  );
}

function fmtWhen(data: Record<string, unknown>): string {
  const start = typeof data.start === "string" ? data.start : "";
  if (!start) return "";
  const d = new Date(start);
  if (Number.isNaN(d.getTime())) return start;
  if (data.all_day) {
    return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
  }
  const when = d.toLocaleString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
  const rawEnd = typeof data.end === "string" ? data.end : "";
  const end = rawEnd ? new Date(rawEnd) : null;
  if (end && !Number.isNaN(end.getTime())) {
    return `${when}–${end.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}`;
  }
  return when;
}

// The appointment.yaml Lifecycle enum; the component maps it to a flag class so
// the theme owns the palette (DESIGN.md: status is a flag enum, never a color).
const APPT_STATUSES = new Set(["tentative", "confirmed", "cancelled", "occurred"]);
function apptStatus(value: unknown): string {
  return typeof value === "string" && APPT_STATUSES.has(value) ? value : "confirmed";
}

/** One appointment: `{title, start, end?, all_day, status, location?, rrule?,
 * recurring, attendees: string[]}` — a read-only card projected from the owner's
 * notes (the manage actions land in P4 PR4). Times localize to the owner's zone;
 * status is a flag enum the theme colors. */
function AppointmentCard({ data }: ViewProps): ReactNode {
  const status = apptStatus(data.status);
  const location = typeof data.location === "string" ? data.location : "";
  const attendees = asStrings(data.attendees);
  return (
    <div className={`tv-appt status-${status}`}>
      <div className="tv-appt-head">
        <span className="tv-appt-title">{String(data.title ?? "Appointment")}</span>
        <span className={`tv-appt-status flag-${status}`}>{status}</span>
      </div>
      <div className="tv-appt-when">{fmtWhen(data)}</div>
      {location && <div className="tv-appt-loc">{location}</div>}
      {data.recurring ? <div className="tv-appt-repeat">repeats</div> : null}
      {attendees.length > 0 && <div className="tv-appt-with">with {attendees.join(", ")}</div>}
    </div>
  );
}

function refKey(ref: CitationRef): string {
  if (ref.kind === "fact") return `fact:${ref.fact_id}`;
  if (ref.kind === "entity") return `entity:${ref.entity_id}`;
  return `note:${ref.note_id}`;
}

/** Pointer-not-copy citation chips from the payload's refs (hover-cards later). */
function CitationCard({ data, refs }: ViewProps): ReactNode {
  return (
    <div className="tv-citations">
      {typeof data.title === "string" && <div className="tv-citations-title">{data.title}</div>}
      <div className="tv-citation-chips">
        {refs.map((ref) => (
          <span key={refKey(ref)} className={`tv-cite kind-${ref.kind}`}>
            {ref.label}
          </span>
        ))}
      </div>
    </div>
  );
}

// --- location views (the first Leaflet-dependent tool-views) ----------------
//
// Coordinates are render-only: lat/lon enter only through the map glue
// (`renderTrail`/`renderPlace`), never as text in the bubble. Times localize to
// the payload's `timezone`; the gap is explained in words by the segments list
// BEFORE the map is opened (DESIGN.md Option B answer-first).

interface MapLeg extends TrailLegData {
  fix_count: number;
  started_at: string;
  ended_at: string;
  distance_m: number;
}
interface MapGap {
  after_leg: number;
  started_at: string;
  ended_at: string;
  seconds: number;
}

function asLegs(value: unknown): MapLeg[] {
  if (!Array.isArray(value)) return [];
  return value.map((leg) => {
    const o = (leg ?? {}) as Record<string, unknown>;
    const rawPoints = Array.isArray(o.points) ? o.points : [];
    const points = rawPoints
      .map((p) => (Array.isArray(p) ? [Number(p[0]), Number(p[1])] : [Number.NaN, Number.NaN]))
      .filter((p): p is [number, number] => !Number.isNaN(p[0]) && !Number.isNaN(p[1]));
    return {
      points,
      fix_count: Number(o.fix_count ?? 0),
      started_at: String(o.started_at ?? ""),
      ended_at: String(o.ended_at ?? ""),
      distance_m: Number(o.distance_m ?? 0),
    };
  });
}

function asGaps(value: unknown): MapGap[] {
  if (!Array.isArray(value)) return [];
  return value.map((gap) => {
    const o = (gap ?? {}) as Record<string, unknown>;
    return {
      after_leg: Number(o.after_leg ?? 0),
      started_at: String(o.started_at ?? ""),
      ended_at: String(o.ended_at ?? ""),
      seconds: Number(o.seconds ?? 0),
    };
  });
}

function fmtTime(iso: string, tz: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const opts: Intl.DateTimeFormatOptions = {
    weekday: "short",
    hour: "numeric",
    minute: "2-digit",
  };
  if (tz) opts.timeZone = tz;
  return d.toLocaleString(undefined, opts);
}

function fmtKm(m: number): string {
  return `${(m / 1000).toFixed(1)} km`;
}

function fmtGap(seconds: number): string {
  const h = seconds / 3600;
  if (h >= 1) return `~${Math.round(h)} h gap`;
  return `~${Math.round(seconds / 60)} min gap`;
}

interface MapStop {
  name: string;
  started_at: string;
  ended_at: string;
  seconds: number;
  fromStart: boolean;
  toLast: boolean;
}
function asStops(value: unknown): MapStop[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((v) => {
    const o = (v ?? {}) as Record<string, unknown>;
    if (typeof o.name !== "string" || typeof o.started_at !== "string") return [];
    return [
      {
        name: o.name,
        started_at: o.started_at,
        ended_at: typeof o.ended_at === "string" ? o.ended_at : o.started_at,
        seconds: typeof o.seconds === "number" ? o.seconds : 0,
        fromStart: o.from_window_start === true,
        toLast: o.to_last_fix === true,
      },
    ];
  });
}
/** A stop the window cut is no arrival or departure: say "until" or "since" instead. */
function stopSpan(stop: MapStop, tz: string | null): string {
  if (stop.toLast && !stop.fromStart) return `since ${fmtTime(stop.started_at, tz)} · still there`;
  if (stop.fromStart && !stop.toLast) return `until ${fmtTime(stop.ended_at, tz)}`;
  return `${fmtTime(stop.started_at, tz)} – ${fmtTime(stop.ended_at, tz)}`;
}
function fmtStay(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return m ? `${h} h ${m} min` : `${h} h`;
}

/** location_map (#3) — Option B answer-first: a tap-to-expand map thumbnail with
 * a text segments list naming each leg + the gap between them. Coordinates render
 * only inside the Leaflet layers (via the mocked `renderTrail`); an empty window
 * shows a "no trail" placeholder, never a blank map. */
function LocationMap({ data }: ViewProps): ReactNode {
  const tz = typeof data.timezone === "string" ? data.timezone : null;
  // Memoize the parsed legs/gaps so they're stable identities the effects can
  // depend on (the payload is immutable for the card's life; this just avoids a
  // fresh array each render driving a redraw).
  const legs = useMemo(() => asLegs(data.legs), [data.legs]);
  const stops = useMemo(() => asStops(data.stops), [data.stops]);
  const gaps = useMemo(() => asGaps(data.gaps), [data.gaps]);
  const freshness = typeof data.freshness === "string" ? data.freshness : "";
  const freshLabel = typeof data.fresh_label === "string" ? data.fresh_label : "";
  const [open, setOpen] = useState(false);
  // The legs list stays folded: the map and the reply carry the answer, and one row per
  // leg and gap buried it (owner, 2026-12-25).
  const [listed, setListed] = useState(false);
  const thumbRef = useRef<HTMLDivElement>(null);
  const fullRef = useRef<HTMLDivElement>(null);

  const hasTrail = legs.some((l) => l.points.length > 0);

  // Draw the (static) thumbnail once the trail is present. The expanded map is
  // drawn lazily when first opened so a collapsed card costs no second Leaflet.
  useEffect(() => {
    if (!hasTrail || !thumbRef.current) return;
    const handle = renderTrail(thumbRef.current, legs, { interactive: false });
    return () => handle.destroy();
  }, [legs, hasTrail]);

  useEffect(() => {
    if (!open || !fullRef.current) return;
    let handle: InlineMapHandle | null = renderTrail(fullRef.current, legs, { interactive: true });
    // Leaflet mis-measures inside a just-expanded box; re-measure next frame.
    const t = setTimeout(() => handle?.invalidate(), 60);
    return () => {
      clearTimeout(t);
      handle?.destroy();
      handle = null;
    };
  }, [open, legs]);

  if (!hasTrail) {
    return <div className="loc-map-empty">No location in this window.</div>;
  }

  // The segments list interleaves legs with the gaps that follow them, so the
  // "no signal" row sits between the two legs it separates.
  const rows: ReactNode[] = [];
  legs.forEach((leg, i) => {
    rows.push(
      // Keyed on the leg's start time (stable + unique per leg); the ordinal in
      // the title is display-only.
      <div className="loc-seg" key={`leg-${leg.started_at}`}>
        <span className="loc-seg-knob" />
        <div>
          <div className="loc-seg-title">
            Leg {i + 1}
            {leg.fix_count ? ` · ${leg.fix_count} fixes` : ""}
          </div>
          <div className="loc-seg-meta">
            {fmtTime(leg.started_at, tz)} – {fmtTime(leg.ended_at, tz)} · {fmtKm(leg.distance_m)}
          </div>
        </div>
      </div>,
    );
    const gap = gaps.find((g) => g.after_leg === i);
    if (gap) {
      rows.push(
        <div className="loc-seg gap" key={`gap-${gap.started_at}`}>
          <span className="loc-seg-knob" />
          <div>
            <div className="loc-seg-title">No signal — route unknown</div>
            <div className="loc-seg-meta">
              {fmtTime(gap.started_at, tz)} – {fmtTime(gap.ended_at, tz)} · {fmtGap(gap.seconds)} ·
              not drawn across
            </div>
          </div>
        </div>,
      );
    }
  });

  return (
    <div className="loc-map">
      <button
        type="button"
        className="loc-map-thumb"
        aria-label={open ? "Collapse map" : "Expand map"}
        onClick={() => setOpen((v) => !v)}
      >
        <div className="loc-map-canvas" ref={thumbRef} />
        <div className="loc-map-overlay">
          {freshLabel && (
            <span className={`loc-map-pill ${freshness === "stale" ? "stale" : "fresh"}`}>
              <span className="loc-map-dot" />
              {freshLabel}
            </span>
          )}
          <span className="loc-map-pill">{open ? "tap to collapse" : "tap to explore"}</span>
        </div>
      </button>
      <div className={`loc-map-full${open ? " open" : ""}`}>
        {open && <div className="loc-map-canvas" ref={fullRef} />}
      </div>
      {stops.length > 0 && (
        <div className="loc-segs">
          <div className="loc-segs-head">
            {typeof data.stops_total === "number" && data.stops_total > stops.length
              ? `Newest ${stops.length} of ${data.stops_total} stops`
              : `${stops.length} stop${stops.length === 1 ? "" : "s"}`}
          </div>
          {stops.map((stop) => (
            <div className="loc-seg" key={`stop-${stop.started_at}`}>
              <span className="loc-seg-knob" />
              <div>
                <div className="loc-seg-title">{stop.name}</div>
                <div className="loc-seg-meta">
                  {stopSpan(stop, tz)} · {fmtStay(stop.seconds)}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
      {legs.length > 1 && (
        <div className="loc-segs">
          <button
            type="button"
            className="loc-segs-head"
            aria-expanded={listed}
            onClick={() => setListed((v) => !v)}
          >
            {legs.length} legs
            {gaps.length ? ` · split at ${gaps.length} gap${gaps.length === 1 ? "" : "s"}` : ""}
            {listed ? " · hide" : " · show"}
          </button>
          {listed && rows}
        </div>
      )}
    </div>
  );
}

interface PlaceChip {
  label: string;
  kind: string;
}
function asChips(value: unknown): PlaceChip[] {
  if (!Array.isArray(value)) return [];
  return value.map((c) => {
    const o = (c ?? {}) as Record<string, unknown>;
    return { label: String(o.label ?? ""), kind: String(o.kind ?? "thing") };
  });
}

/** place_card (#4) — a dense one-row place dossier: a mini-map beside the
 * title/address/stats. The address is a NAME, never coordinates (the center
 * reaches only the mocked `renderPlace`). Derived stats are OWNER-GATED: a
 * payload without `owner: true` omits the whole stat block (a narrowed/non-owner
 * session never sees visit counts). Entity chips are note-sourced. */
function PlaceCard({ data }: ViewProps): ReactNode {
  const mapRef = useRef<HTMLDivElement>(null);
  const center = Array.isArray(data.center) ? data.center : null;
  const lat = center ? Number(center[0]) : Number.NaN;
  const lon = center ? Number(center[1]) : Number.NaN;
  const hasCenter = !Number.isNaN(lat) && !Number.isNaN(lon);
  const radius = typeof data.radius_m === "number" ? data.radius_m : null;
  const owner = data.owner === true;
  const stats = owner && Array.isArray(data.stats) ? data.stats : [];
  const chips = asChips(data.chips);

  useEffect(() => {
    if (!hasCenter || !mapRef.current) return;
    const handle = renderPlace(mapRef.current, [lat, lon], radius);
    return () => handle.destroy();
  }, [hasCenter, lat, lon, radius]);

  return (
    <div className="loc-pc-card">
      <div className="loc-pc">
        {hasCenter && <div className="loc-pc-mini" ref={mapRef} />}
        <div className="loc-pc-main">
          <div className="loc-pc-title">{String(data.name ?? "Place")}</div>
          {typeof data.address === "string" && data.address && (
            <div className="loc-pc-addr">{data.address}</div>
          )}
          {owner && stats.length > 0 && (
            <div className="loc-pc-stats">
              {stats.map((s) => {
                const o = (s ?? {}) as Record<string, unknown>;
                const label = String(o.label ?? "");
                return (
                  <div className="loc-pc-stat" key={label}>
                    <div className="loc-pc-num">{String(o.value ?? "")}</div>
                    <div className="loc-pc-lbl">{label}</div>
                  </div>
                );
              })}
            </div>
          )}
          {owner && stats.length > 0 && <div className="loc-pc-owner">owner-only stats</div>}
        </div>
      </div>
      {chips.length > 0 && (
        <>
          <div className="loc-pc-chips">
            {chips.map((c) => (
              <span className={`loc-pc-chip kind-${c.kind}`} key={`${c.kind}:${c.label}`}>
                {c.label}
              </span>
            ))}
          </div>
          <div className="loc-pc-chipnote">From notes about this place.</div>
        </>
      )}
    </div>
  );
}

// generated_image (#5) — the image-gen tool's in-chat card. Data-only slots:
// {image_id, kind, prompt, width, height, model}. The component BUILDS the
// <img> srcs from image_id (invariant #9: never a model-authored URL) and sizes
// the frame from width/height to avoid layout shift. A `generate` renders a
// single sized image; an `edit` renders the source→result as a swipe compare
// (before = the source bytes resolved by id, after = the result) plus a
// Compare/Before/After toggle for accessibility.

// Clamp a parsed dimension to a sane positive integer (a 0 or NaN would make the
// frame's aspect-ratio collapse); falls back to a square so layout is stable.
function asDim(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? Math.round(n) : 512;
}

// The before/after wipe. The picture itself is display-only so a finger on a tall,
// screen-filling edit still scrolls the page; the line is moved from a scrub bar under
// it that sticks to the bottom of the scroller while any of the picture is on screen
// (docs/mocks/before-after-sticky-scrub.html). The bar is touch-action:pan-y, so a
// vertical swipe that starts on it scrolls too (the browser cancels our pointer).
// Exported so the image-launcher screen reuses the same swipe-compare rather than
// duplicating it (the .tv-genimg-* classes work in either scope, see styles.css).
// The sampler's live preview is a small latent approximation, not the decoded image:
// sharper than this its pixels and color noise show. The live card stops sharpening at
// it and a result's placeholder holds the same frame at the same blur, so the hand-off
// from the live card to the final view doesn't jump.
export const PREVIEW_BLUR_FLOOR = 3;

// The final picture's fade-in over its placeholder (styles.css .tv-genimg-frame .tv-genimg-img).
const IMAGE_FADE_MS = 900;

// How long the finished edit holds on its BEFORE before the wipe slides across to AFTER.
const EDIT_REVEAL_DELAY_MS = 700;

// A chat picture whose one fetch failed (a network blip mid-turn, the box busy) used to stay
// broken until the PWA reloaded, and a broken <img> lays out its alt text: for an edit that
// is the whole instruction, spilled over the card. So a failed load retries on its own, with
// a cache-busting query so the browser doesn't hand back the failure, and comes back once
// more when the tab returns or the network does. Only after that does it give up, to a
// plain notice with a Retry button rather than the alt text.
const IMAGE_RETRY_DELAYS_MS = [1500, 4000, 10000];

export function useRetryingImage(src: string): {
  src: string;
  /** Hidden while a retry is pending or after giving up, so no alt text ever lays out. */
  showImg: boolean;
  failed: boolean;
  onError: () => void;
  retry: () => void;
} {
  const [attempt, setAttempt] = useState(0);
  const [waiting, setWaiting] = useState(false);
  const [failed, setFailed] = useState(false);
  // A new picture (another id) starts clean.
  const [prevSrc, setPrevSrc] = useState(src);
  if (prevSrc !== src) {
    setPrevSrc(src);
    setAttempt(0);
    setWaiting(false);
    setFailed(false);
  }
  const retry = useCallback(() => {
    setFailed(false);
    setWaiting(false);
    setAttempt((a) => a + 1);
  }, []);
  const onError = useCallback(() => {
    setWaiting(true);
  }, []);
  useEffect(() => {
    if (!waiting || failed) return;
    const delay = IMAGE_RETRY_DELAYS_MS[attempt];
    if (delay === undefined) {
      setFailed(true);
      return;
    }
    const id = setTimeout(() => {
      setWaiting(false);
      setAttempt((a) => a + 1);
    }, delay);
    return () => clearTimeout(id);
  }, [waiting, failed, attempt]);
  useEffect(() => {
    if (!failed) return;
    const again = (): void => {
      if (document.visibilityState === "visible") retry();
    };
    window.addEventListener("online", again);
    document.addEventListener("visibilitychange", again);
    return () => {
      window.removeEventListener("online", again);
      document.removeEventListener("visibilitychange", again);
    };
  }, [failed, retry]);
  const busted = attempt === 0 ? src : `${src}${src.includes("?") ? "&" : "?"}retry=${attempt}`;
  // A data: or blob: URL can't fail transiently and can't take a query.
  const plain = src.startsWith("data:") || src.startsWith("blob:");
  return {
    src: plain ? src : busted,
    showImg: !waiting && !failed,
    failed,
    onError,
    retry,
  };
}

function ImageLoadFailed({ onRetry }: { onRetry: () => void }): ReactNode {
  return (
    <output className="tv-genimg-fail">
      <span>Picture didn't load</span>
      <button
        type="button"
        onClick={(e) => {
          // Inside the zoomable frame: a retry is not a tap to expand.
          e.stopPropagation();
          onRetry();
        }}
      >
        Retry
      </button>
    </output>
  );
}

export function EditCompare({
  beforeSrc,
  afterSrc,
  width,
  height,
  alt,
  placeholder = "",
}: {
  beforeSrc: string;
  afterSrc: string;
  width: number;
  height: number;
  alt: string;
  /** The live render's last frame: shown over the compare until both pictures load. */
  placeholder?: string;
}): ReactNode {
  const ref = useRef<HTMLDivElement>(null);
  // Fresh off a live render the edit opens on the whole BEFORE, then the wipe slides all the
  // way across so it ends on the edit alone (owner, 2026-12-15: revealed, not stopped half
  // way); reopened, it starts in the middle.
  const [pos, setPos] = useState(placeholder ? 100 : 50); // wipe position, 0–100 (% from left)
  const [loaded, setLoaded] = useState({ before: false, after: false });
  const before = useRetryingImage(beforeSrc);
  const after = useRetryingImage(afterSrc);
  // A picture that gave up still lifts the placeholder: a notice beats hiding the edit.
  // Latched: a Retry after giving up must not fade the live frame back over a loaded half.
  const [wasReady, setWasReady] = useState(false);
  const ready = wasReady || ((loaded.before || before.failed) && (loaded.after || after.failed));
  if (ready && !wasReady) setWasReady(true);
  const [revealing, setRevealing] = useState(false);
  const touched = useRef(false);

  useEffect(() => {
    if (!placeholder || !ready) return;
    const id = setTimeout(() => {
      if (touched.current) return;
      setRevealing(true);
      setPos(0);
    }, EDIT_REVEAL_DELAY_MS);
    return () => clearTimeout(id);
  }, [placeholder, ready]);

  // The owner takes the line: the one-shot slide-in stops and the line follows them
  // directly (a transition on a drag would make it lag the finger).
  function take(): void {
    touched.current = true;
    setRevealing(false);
  }
  // A press only moves the line once it turns into a sideways drag or ends as a tap.
  // Chrome sends a pointermove or two inside its touch slop before it cancels a
  // vertical swipe into a scroll, so a move counts only once it's clearly sideways.
  const press = useRef<{ id: number; x: number; y: number; dragging: boolean } | null>(null);

  function clamp(p: number): number {
    return Math.max(0, Math.min(100, p));
  }

  // Measured against the picture (the bar spans the same width) so the thumb stays
  // directly under the line.
  function moveTo(clientX: number): void {
    const el = ref.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0) return;
    setPos(clamp(((clientX - rect.left) / rect.width) * 100));
  }

  const rounded = Math.round(pos);
  return (
    <div
      className={`tv-genimg-cmpwrap${revealing ? " revealing" : ""}`}
      style={{ ["--pos" as string]: `${pos}%` }}
    >
      <div ref={ref} className="tv-genimg-cmp" style={{ aspectRatio: `${width} / ${height}` }}>
        {before.showImg && (
          <img
            className="tv-genimg-img"
            src={before.src}
            alt={`Before: ${alt}`}
            width={width}
            height={height}
            onLoad={() => setLoaded((l) => ({ ...l, before: true }))}
            onError={before.onError}
          />
        )}
        <div className="tv-genimg-after">
          {after.showImg && (
            <img
              className="tv-genimg-img"
              src={after.src}
              alt={`After: ${alt}`}
              width={width}
              height={height}
              onLoad={() => setLoaded((l) => ({ ...l, after: true }))}
              onError={after.onError}
            />
          )}
        </div>
        {placeholder && (
          <img
            className={`tv-genimg-ph${ready ? " gone" : ""}`}
            src={placeholder}
            alt=""
            aria-hidden="true"
            style={{ filter: `blur(${PREVIEW_BLUR_FLOOR}px)` }}
          />
        )}
        {(before.failed || after.failed) && (
          <ImageLoadFailed
            onRetry={() => {
              if (before.failed) before.retry();
              if (after.failed) after.retry();
            }}
          />
        )}
        <span className="tv-genimg-lbl b">BEFORE</span>
        <span className="tv-genimg-lbl a">AFTER</span>
        <div className="tv-genimg-handle" aria-hidden="true" />
      </div>
      <div
        className="tv-genimg-scrub"
        role="slider"
        tabIndex={0}
        aria-label="Before/after position"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={rounded}
        aria-valuetext={`${rounded}% before`}
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          take();
          press.current = { id: e.pointerId, x: e.clientX, y: e.clientY, dragging: false };
          e.currentTarget.setPointerCapture?.(e.pointerId);
        }}
        onPointerMove={(e) => {
          const p = press.current;
          if (p?.id !== e.pointerId) return;
          // A mouse can't scroll by dragging, so any mouse drag is a scrub.
          if (!p.dragging && e.pointerType !== "mouse") {
            const dx = Math.abs(e.clientX - p.x);
            if (dx < 6 || dx < Math.abs(e.clientY - p.y)) return;
            p.dragging = true;
          }
          moveTo(e.clientX);
        }}
        onPointerUp={(e) => {
          const p = press.current;
          // A tap (or the end of a drag) lands the line; a press that wandered
          // vertically without ever going sideways was a scroll attempt, not a tap.
          if (p?.id === e.pointerId && (p.dragging || Math.abs(e.clientY - p.y) < 10)) {
            moveTo(e.clientX);
          }
          press.current = null;
        }}
        onPointerCancel={() => {
          press.current = null;
        }}
        onKeyDown={(e) => {
          const step = e.shiftKey ? 10 : 2;
          const next =
            e.key === "ArrowLeft"
              ? pos - step
              : e.key === "ArrowRight"
                ? pos + step
                : e.key === "Home"
                  ? 0
                  : e.key === "End"
                    ? 100
                    : null;
          if (next === null) return;
          e.preventDefault();
          take();
          setPos(clamp(next));
        }}
      >
        <span className={`tv-genimg-end b${pos < 26 ? " hide" : ""}`} aria-hidden="true">
          BEFORE
        </span>
        <span className={`tv-genimg-end a${pos > 74 ? " hide" : ""}`} aria-hidden="true">
          AFTER
        </span>
        <span className="tv-genimg-thumb" aria-hidden="true">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M9 7l-5 5 5 5M15 7l5 5-5 5" />
          </svg>
        </span>
      </div>
    </div>
  );
}

// The clickable image frame shared by a generated image and an edit's "Edited" view:
// the picture fills the frame, fades in over its placeholder/skeleton, and opens the
// full-screen pinch/zoom viewer on tap. Exported for the image-launcher screen's
// result + gallery lightbox (same reuse note as EditCompare).
export function ImageFrame({
  src,
  fullSrc,
  alt,
  width,
  height,
  placeholder = "",
}: {
  src: string;
  /** What the full-screen viewer opens, when the frame shows a small version of it. */
  fullSrc?: string | undefined;
  alt: string;
  width: number;
  height: number;
  placeholder?: string;
}): ReactNode {
  const [loaded, setLoaded] = useState(false);
  // The placeholder stays beneath until the image has finished fading in over it, so the
  // fade runs from the preview to the picture rather than through an empty frame.
  const [settled, setSettled] = useState(false);
  const [zoom, setZoom] = useState(false);
  const img = useRetryingImage(src);
  // No transition runs for a picture that was cached (it is opaque before first paint) or
  // laid out hidden, so the end event never comes: settle a beat after the fade regardless.
  useEffect(() => {
    if (!loaded) return;
    const id = setTimeout(() => setSettled(true), IMAGE_FADE_MS + 300);
    return () => clearTimeout(id);
  }, [loaded]);
  if (img.failed) {
    return (
      <div className="tv-genimg-frame" style={{ aspectRatio: `${width} / ${height}` }}>
        <ImageLoadFailed onRetry={img.retry} />
      </div>
    );
  }
  return (
    <>
      <button
        type="button"
        className="tv-genimg-frame"
        style={{ aspectRatio: `${width} / ${height}` }}
        onClick={() => setZoom(true)}
        aria-label="Expand image to full screen"
      >
        {!settled &&
          (placeholder ? (
            <img
              className="tv-genimg-ph"
              src={placeholder}
              alt=""
              aria-hidden="true"
              style={{ filter: `blur(${PREVIEW_BLUR_FLOOR}px)` }}
            />
          ) : (
            <div className="tv-genimg-skeleton" />
          ))}
        {img.showImg && (
          <img
            className="tv-genimg-img"
            src={img.src}
            alt={alt}
            width={width}
            height={height}
            onLoad={() => setLoaded(true)}
            onError={img.onError}
            onTransitionEnd={() => setSettled(true)}
            style={{ opacity: loaded ? 1 : 0 }}
          />
        )}
        <span className="tv-genimg-expand" aria-hidden="true">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M9 3H5a2 2 0 0 0-2 2v4M15 3h4a2 2 0 0 1 2 2v4M9 21H5a2 2 0 0 1-2-2v-4M15 21h4a2 2 0 0 0 2-2v-4" />
          </svg>
        </span>
      </button>
      {zoom && <Lightbox src={fullSrc ?? src} alt={alt} onClose={() => setZoom(false)} />}
    </>
  );
}

function GeneratedImage({ data }: ViewProps): ReactNode {
  const imageId = String(data.image_id ?? "");
  const kind = data.kind === "edit" ? "edit" : "generate";
  const prompt = typeof data.prompt === "string" ? data.prompt : "";
  const width = asDim(data.width);
  const height = asDim(data.height);
  const model = typeof data.model === "string" ? data.model : "";
  const seed = typeof data.seed === "number" ? data.seed : null;
  const provenance = typeof data.provenance === "string" ? data.provenance : "";
  const alt = prompt || "Generated image";
  // A provenanced still (a grabbed video frame / a fetched web image) is NOT a render:
  // label its origin honestly and drop the seed/model line, which would otherwise read
  // "seed 0 · web_fetch". A real generation/edit surfaces its seed so the owner can reuse it.
  const originLabel =
    provenance === "ffmpeg"
      ? "grabbed from video"
      : provenance === "web_fetch"
        ? "fetched from web"
        : provenance === "compare"
          ? "side-by-side comparison"
          : provenance === "canvas"
            ? "drawn on the canvas"
            : provenance === "html"
              ? "rendered page"
              : provenance === "jstream"
                ? "from JStream"
                : provenance === "jcontrol"
                  ? "from JControl"
                  : provenance === "desktop"
                    ? "from Jerv's desktop"
                    : provenance === "cast"
                      ? "cast to a TV"
                      : provenance === "widget"
                        ? "drawn by a widget"
                        : "";
  const meta = originLabel
    ? `${width} × ${height} · ${originLabel}`
    : `${width} × ${height}${seed !== null ? ` · seed ${seed}` : ""}${model ? ` · ${model}` : ""}`;

  if (kind === "edit") {
    return (
      <EditView
        beforeSrc={generatedImageSourceUrl(imageId)}
        afterSrc={generatedImageUrl(imageId)}
        width={width}
        height={height}
        alt={alt}
        meta={meta}
        placeholder={typeof data.placeholder_data_uri === "string" ? data.placeholder_data_uri : ""}
      />
    );
  }

  return (
    <GenerateImage
      src={generatedImageSmallUrl(imageId, 1280)}
      fullSrc={generatedImageUrl(imageId)}
      alt={alt}
      meta={meta}
      data={data}
      action={provenance === "desktop" ? <TakeControlButton /> : null}
    />
  );
}

/** `{caption, images: [{image_id, width, height}]}` — pictures a tool fetched for the
 * AGENT to look at (a JStream snapshot jerv took to check its work). The working, not the
 * answer (owner, 2026-12-05: "I don't want to see every image the agent requests"), so it is
 * a STEP view: the owner finds it by expanding the step, never in the bubble. Data-only: the
 * component builds each src from the id (invariant #9). */
function StepImages({ data }: ViewProps): ReactNode {
  const caption = typeof data.caption === "string" ? data.caption : "";
  const images = Array.isArray(data.images) ? (data.images as Record<string, unknown>[]) : [];
  const ids = images.flatMap((i) => (typeof i.image_id === "string" ? [i] : []));
  // Opened in the app's own lightbox, like every other chat picture. A link opened a new
  // tab, a top-level navigation the same-site guard (api/same_site.py) refuses.
  const [zoom, setZoom] = useState<string | null>(null);
  if (ids.length === 0) return null;
  const alt = caption || "picture the agent looked at";
  return (
    <div className="tv-stepimages">
      {ids.map((image, n) => {
        const id = String(image.image_id);
        const width = asDim(image.width);
        const height = asDim(image.height);
        return (
          <button
            key={id}
            type="button"
            className="tv-stepimages-open"
            aria-label={ids.length > 1 ? `Open ${alt} (${n + 1} of ${ids.length})` : `Open ${alt}`}
            onClick={() => setZoom(id)}
          >
            <img
              src={generatedImageUrl(id)}
              alt={alt}
              width={width || undefined}
              height={height || undefined}
              loading="lazy"
            />
          </button>
        );
      })}
      {caption && <div className="tv-stepimages-caption">{caption}</div>}
      {zoom && <Lightbox src={generatedImageUrl(zoom)} alt={alt} onClose={() => setZoom(null)} />}
    </div>
  );
}

/** `{attachment_id, source, media?, filename, model?, duration_ms?, words: [...]}` —
 * the media-transcript card. The component builds the media src from the id +
 * source (a chat attachment for jerv's tool, a note attachment otherwise) and
 * renders a <video> when `media` is "video", else an <audio> player; no URL rides
 * the payload (invariant #9). */
function Transcript({ data }: ViewProps): ReactNode {
  const attachmentId = String(data.attachment_id ?? "");
  const source = data.source === "note" ? "note" : "chat";
  const audioUrl =
    source === "note" ? attachmentUrl(attachmentId) : chatAttachmentUrl(attachmentId);
  return (
    <AudioTranscript
      audioUrl={audioUrl}
      media={data.media === "video" ? "video" : "audio"}
      filename={typeof data.filename === "string" ? data.filename : "audio"}
      model={typeof data.model === "string" ? data.model : undefined}
      durationMs={typeof data.duration_ms === "number" ? data.duration_ms : null}
      words={transcriptWords(data.words)}
      text={typeof data.text === "string" ? data.text : undefined}
    />
  );
}

/** Map the tool-view frame shape ({t_ms, caption, thumb_id?, thumb_data_uri?}) to the
 * card's props. An attachment frame builds its thumbnail src from its blob id via
 * `thumbUrl` (the backend validates the id against the attachment's stored frames under
 * the firewall); a stream frame — which has no served route — carries a small inline
 * `thumb_data_uri` the server built (no external fetch, #9), used as the src directly. A
 * frame with neither renders without a still. */
function videoFrames(value: unknown, thumbUrl: ((thumbId: string) => string) | null): VideoFrame[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((f): VideoFrame[] => {
    if (typeof f !== "object" || f === null) return [];
    const o = f as Record<string, unknown>;
    if (typeof o.caption !== "string") return [];
    const inline = typeof o.thumb_data_uri === "string" ? o.thumb_data_uri : undefined;
    const built = thumbUrl && typeof o.thumb_id === "string" ? thumbUrl(o.thumb_id) : undefined;
    return [
      {
        tMs: typeof o.t_ms === "number" ? o.t_ms : 0,
        caption: o.caption,
        thumbUrl: inline ?? built,
      },
    ];
  });
}

/** `{attachment_id?, source, filename, summary, duration_ms, frames:[{t_ms, caption,
 * thumb_id}], transcript:{text, words}|null, stream_url?, is_live?}` — the analyze_video
 * thumb_id?, thumb_data_uri?}], transcript:{text, words}|null, stream_url?, is_live?}` —
 * the analyze_video / analyze_stream card. An attachment source builds media + thumbnail
 * srcs from the id (a chat attachment for jerv's tool, a note attachment otherwise); a
 * `stream` source (analyze_stream) has no attachment, so it renders no <video> and its
 * frames carry a small server-built inline `thumb_data_uri` (no external fetch, #9); a
 * YouTube stream also carries `youtube_id`, which the card embeds as a player synced to
 * the timeline (the #9 exception). No URL rides the payload. */
function VideoAnalysisView({ data }: ViewProps): ReactNode {
  const attachmentId = String(data.attachment_id ?? "");
  const source =
    data.source === "note" || data.source === "stream" || data.source === "kept"
      ? data.source
      : "chat";
  // A kept video (its chat deleted) plays from the Kept shelf's own copy, with no thumbs.
  // A stream (analyze_stream) has no playable local attachment and no served thumbnail
  // route — the card drops the <video> (embedding the YouTube player instead when the
  // source is YouTube) and renders frames from their inline thumb. A note/chat
  // attachment builds its media + thumb srcs from the id (no URL rides the payload,
  // invariant #9); thumbnails are served only for chat attachments.
  const videoUrl =
    source === "stream"
      ? undefined
      : source === "kept"
        ? keptFileUrl(String(data.kept_id ?? ""))
        : source === "note"
          ? attachmentUrl(attachmentId)
          : chatAttachmentUrl(attachmentId);
  const youtubeId =
    source === "stream" && typeof data.youtube_id === "string" && data.youtube_id
      ? data.youtube_id
      : undefined;
  // A stream carries its liveness + page URL for the header LIVE badge and source chip
  // (data, not a rendered resource — the chip is a user-tapped link, #9).
  const isLive = source === "stream" && data.is_live === true;
  const sourceUrl =
    source === "stream" && typeof data.stream_url === "string" && data.stream_url
      ? data.stream_url
      : undefined;
  const thumbUrl =
    source === "chat" ? (id: string) => chatAttachmentThumbUrl(attachmentId, id) : null;
  const transcript =
    data.transcript && typeof data.transcript === "object"
      ? (data.transcript as Record<string, unknown>)
      : null;
  return (
    <VideoAnalysis
      videoUrl={videoUrl}
      youtubeId={youtubeId}
      isLive={isLive}
      sourceUrl={sourceUrl}
      filename={typeof data.filename === "string" ? data.filename : "video"}
      summary={typeof data.summary === "string" ? data.summary : ""}
      frames={videoFrames(data.frames, thumbUrl)}
      words={transcriptWords(transcript?.words)}
      transcriptText={typeof transcript?.text === "string" ? transcript.text : undefined}
      transcriptSource={
        typeof data.transcript_source === "string" ? data.transcript_source : undefined
      }
    />
  );
}

/** `{result_id, result_view, title, ...}` — the task_status card for a deferred tool call
 * (DEFERRED_TOOL_CALLS_PLAN.md P3). It polls the background job's progress and, on
 * completion, swaps to the result view named by `result_view` (today always
 * video_analysis — the analyze_stream deferral is the first adopter). The result data the
 * job stored is the same video_analysis payload the in-turn card gets, so the swap is
 * seamless. Reusable: a future deferred tool adds a branch for its own result view. */
function TaskStatusView({ data, onDeferredComplete }: ViewProps): ReactNode {
  const resultId = typeof data.result_id === "string" ? data.result_id : "";
  const title = typeof data.title === "string" ? data.title : "Working…";
  if (!resultId) return null;
  return (
    <TaskStatus
      resultId={resultId}
      title={title}
      renderResult={(result) => <VideoAnalysisView data={result} refs={[]} />}
      onComplete={onDeferredComplete}
    />
  );
}

function GenerateImage({
  src,
  fullSrc,
  alt,
  meta,
  data,
  action = null,
}: {
  src: string;
  fullSrc?: string | undefined;
  alt: string;
  meta: string;
  data: Record<string, unknown>;
  /** What the card offers under its caption (a desktop screenshot's Take control). */
  action?: ReactNode;
}): ReactNode {
  // The last live preview frame, handed down from the in-flight turn (live only, absent
  // on reopen): held as the placeholder until the full-res image loads, so there's no
  // blank gap between "finalizing" and the rendered image.
  const placeholder =
    typeof data.placeholder_data_uri === "string" ? data.placeholder_data_uri : "";
  return (
    <div className="tv-genimg">
      <ImageFrame
        src={src}
        fullSrc={fullSrc}
        alt={alt}
        width={asDim(data.width)}
        height={asDim(data.height)}
        placeholder={placeholder}
      />
      <div className="tv-genimg-cap">{meta}</div>
      {action}
    </div>
  );
}

// An edit result with two modes: Compare (the before/after wipe) and Edited (just the
// new picture, click to pinch/zoom like a generated image). The owner wanted out of
// the slider into a plain, zoomable view of the result.
function EditView({
  beforeSrc,
  afterSrc,
  width,
  height,
  alt,
  meta,
  placeholder,
}: {
  beforeSrc: string;
  afterSrc: string;
  width: number;
  height: number;
  alt: string;
  meta: string;
  placeholder: string;
}): ReactNode {
  // Shared by every edit card: Edited picked on one shows every edit that way.
  const mode = useEditViewMode();
  // The live frame and the wipe's slide-in are the hand-off from the render, played once:
  // coming back to Compare later (from this card or another) opens straight on the middle.
  const [introDone, setIntroDone] = useState(false);
  if (mode === "edited" && !introDone) setIntroDone(true);
  return (
    <div className="tv-genimg">
      {mode === "compare" ? (
        <EditCompare
          beforeSrc={beforeSrc}
          afterSrc={afterSrc}
          width={width}
          height={height}
          alt={alt}
          placeholder={introDone ? "" : placeholder}
        />
      ) : (
        <ImageFrame
          src={afterSrc}
          alt={alt}
          width={width}
          height={height}
          placeholder={placeholder}
        />
      )}
      <div className="tv-genimg-acts">
        <span className="tv-genimg-cap">{meta}</span>
        {/* Icon-only toggle: text labels overflowed and wrapped the row; the glyphs
            keep the segment to a fixed width so the meta caption can take the rest. */}
        {/* biome-ignore lint/a11y/useSemanticElements: a 2-button toggle group; a <fieldset> is overkill */}
        <div className="tv-genimg-seg" role="group" aria-label="Edit view">
          <button
            type="button"
            className={mode === "compare" ? "on" : ""}
            aria-pressed={mode === "compare"}
            aria-label="Compare"
            title="Compare"
            onClick={() => setEditViewMode("compare")}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <rect x="3" y="5" width="18" height="14" rx="2" />
              <path d="M12 5v14" />
              <path className="fill" d="M5 6h6v12H5z" />
            </svg>
          </button>
          <button
            type="button"
            className={mode === "edited" ? "on" : ""}
            aria-pressed={mode === "edited"}
            aria-label="Edited"
            title="Edited"
            onClick={() => setEditViewMode("edited")}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 20h9" />
              <path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4 12.5-12.5z" />
            </svg>
          </button>
        </div>
      </div>
    </div>
  );
}

/** Host-metrics history (the `query_server_metrics` tool's view): the same
 * sparkline stack the Ops screen draws, from data-only points
 * (`{range, resolution, points: MetricPoint[]}`). */
function ServerMetrics({ data }: ViewProps): ReactNode {
  const points = (Array.isArray(data.points) ? data.points : []) as MetricPoint[];
  const range = typeof data.range === "string" ? data.range : "";
  // A view from before the 5 s sampler carries no width; its raw buckets were 30 s.
  const step =
    typeof data.step_seconds === "number"
      ? data.step_seconds
      : data.resolution === "hourly"
        ? 3600
        : 30;
  if (points.length === 0) {
    return <p className="tv-metrics-empty">No host-metrics samples recorded.</p>;
  }
  return (
    <div className="tv-metrics">
      <div className="tv-metrics-head">
        <span>Server health{range ? ` · ${range}` : ""}</span>
        <span className="tv-metrics-sub">{`${points.length} buckets of ${bucketWidth(step)}`}</span>
      </div>
      <TimeSeriesPlot series={serverMetricSeries(points)} />
    </div>
  );
}

// --- weather_card ----------------------------------------------------------
// jerv's in-chat forecast (docs/reference/DESIGN.md "weather_card tool-view", variant A —
// hero + hourly strip). Data-only slots, no URLs (#9); `cond` is a closed enum and
// `is_day` a flag the component maps to an inline glyph — the model never sends a
// glyph, an icon URL, or a color.

type WxCond = "clear" | "partly" | "cloudy" | "rain" | "storm" | "snow" | "fog";
const WX_CONDS = new Set<WxCond>(["clear", "partly", "cloudy", "rain", "storm", "snow", "fog"]);
function wxCond(value: unknown): WxCond {
  return typeof value === "string" && WX_CONDS.has(value as WxCond) ? (value as WxCond) : "cloudy";
}
function wxNum(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) ? Math.round(n) : 0;
}
// The heat-index warn line: a feels-like at or above this reads amber (the warn tone),
// and the day's peak feels-like surfaces its own callout — the heat-advisory threshold the
// raw air temperature hides (docs/reference/DESIGN.md "a high heat index reads amber").
const WX_HEAT_F = 100;

/** A condition glyph drawn inline (no fetched icons, #9). `day` picks the night
 * variant for clear/partly skies; the other conditions read the same day or night. */
function WeatherGlyph({ cond, day }: { cond: WxCond; day: boolean }): ReactNode {
  if (!day && cond === "clear") {
    return (
      <svg viewBox="0 0 24 24" className="tv-wx-svg" aria-hidden="true">
        <path d="M20 14.5A8 8 0 1 1 9.5 4 6.3 6.3 0 0 0 20 14.5z" />
      </svg>
    );
  }
  if (!day && cond === "partly") {
    return (
      <svg viewBox="0 0 24 24" className="tv-wx-svg" aria-hidden="true">
        <path d="M15.5 5.2A5 5 0 0 0 9 8.5" />
        <path d="M7 18h9a3.2 3.2 0 0 0 .2-6.4 4.3 4.3 0 0 0-8-1.2A3.4 3.4 0 0 0 7 18z" />
      </svg>
    );
  }
  const paths: Record<WxCond, ReactNode> = {
    clear: (
      <>
        <circle cx="12" cy="12" r="4.4" />
        <path d="M12 3v1.5M12 19.5V21M4.5 12H3M21 12h-1.5M6.4 6.4l-1-1M18.6 18.6l-1-1M17.6 6.4l1-1M5.4 18.6l1-1" />
      </>
    ),
    partly: (
      <>
        <path d="M8 6a3 3 0 0 1 5.4 1" />
        <path d="M12 3.5v1M5.6 6.4l-.7-.7M17.5 6l.7-.7" />
        <path d="M7 18h9a3.2 3.2 0 0 0 .2-6.4 4.3 4.3 0 0 0-8-1.2A3.4 3.4 0 0 0 7 18z" />
      </>
    ),
    cloudy: <path d="M7 18h10a3.4 3.4 0 0 0 .3-6.8 4.6 4.6 0 0 0-8.8-1.2A3.6 3.6 0 0 0 7 18z" />,
    rain: (
      <>
        <path d="M7 15h9a3.2 3.2 0 0 0 .3-6.4 4.3 4.3 0 0 0-8.2-1.1A3.4 3.4 0 0 0 7 15z" />
        <path d="M8 18l-1 2.5M12 18l-1 2.5M16 18l-1 2.5" />
      </>
    ),
    storm: (
      <>
        <path d="M7 15h9a3.2 3.2 0 0 0 .3-6.4 4.3 4.3 0 0 0-8.2-1.1A3.4 3.4 0 0 0 7 15z" />
        <path d="M12 16l-2 3.5h3L11 23" />
      </>
    ),
    snow: (
      <>
        <path d="M7 15h9a3.2 3.2 0 0 0 .3-6.4 4.3 4.3 0 0 0-8.2-1.1A3.4 3.4 0 0 0 7 15z" />
        <path d="M9 19h.01M12 20.5h.01M15 19h.01" />
      </>
    ),
    fog: (
      <>
        <path d="M7 13h10a3.4 3.4 0 0 0 .3-6.8 4.6 4.6 0 0 0-8.8-1.2A3.6 3.6 0 0 0 7 13z" />
        <path d="M5 17h14M7 20h10" />
      </>
    ),
  };
  return (
    <svg viewBox="0 0 24 24" className="tv-wx-svg" aria-hidden="true">
      {paths[cond]}
    </svg>
  );
}

/** A drop glyph for the precip-chance line under an hour. */
function DropGlyph(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" className="tv-wx-drop" aria-hidden="true">
      <path d="M12 3s5 6 5 10a5 5 0 0 1-10 0c0-4 5-10 5-10z" />
    </svg>
  );
}

interface WxHour {
  label: string;
  temp_f: number;
  cond: WxCond;
  is_day: boolean;
  pop: number;
}

interface WxDay {
  label: string;
  cond: WxCond;
  hi_f: number;
  lo_f: number;
  feels_hi_f: number;
  pop: number;
}

/** A small warn triangle for the heat-index callout — inline SVG, no fetched icon (#9). */
function HeatGlyph(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" className="tv-wx-heat-svg" aria-hidden="true">
      <path d="M12 4l9 16H3z" />
      <path d="M12 10v4M12 17h.01" />
    </svg>
  );
}

/** The week card's daily list: one row per day with a temp-range bar scaled to the
 * week's own min/max, so the warm and cool days read at a glance. */
function DailyList({ days }: { days: WxDay[] }): ReactNode {
  const min = Math.min(...days.map((d) => d.lo_f));
  const max = Math.max(...days.map((d) => d.hi_f));
  const span = max - min || 1;
  return (
    <div className="tv-wx-days">
      {days.map((d, i) => {
        // Every bar shares the week's minimum as a common left baseline and runs
        // out to that day's high, so a longer bar means a hotter day — daily
        // differences read at a glance instead of floating at varied offsets.
        const width = ((d.hi_f - min) / span) * 100;
        // A heat day: the peak feels-like clears the warn line and runs above the air
        // high, so the row flags how hot it will actually feel — not just the air temp.
        const hot = d.feels_hi_f >= WX_HEAT_F && d.feels_hi_f > d.hi_f;
        return (
          // Positional daily rows have no stable id; the day label + index key it.
          <div className="tv-wx-day" key={`${d.label}-${i}`}>
            <div className="tv-wx-dlabel">{d.label}</div>
            <WeatherGlyph cond={d.cond} day={true} />
            <div className={`tv-wx-dpop${d.pop > 0 ? "" : " none"}`}>
              <DropGlyph />
              {d.pop}%
            </div>
            <div className="tv-wx-drange">
              <span className="tv-wx-dlo">{d.lo_f}°</span>
              <span className="tv-wx-dtrack">
                <span className="tv-wx-dfill" style={{ left: 0, width: `${width}%` }} />
              </span>
              <span className="tv-wx-dhi">{d.hi_f}°</span>
              {hot && (
                <span className="tv-wx-dfeels" title="peak heat index">
                  feels {d.feels_hi_f}°
                </span>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** The official NWS alert banner atop the weather card — the card's ONE watch/warning
 * surface (NWS-sourced). A `warning` reads rose (danger); a `watch` or `advisory` reads
 * amber (caution). The event + headline are NWS strings rendered as escaped text content
 * (never markup, #9); `+N more` notes other active alerts folded behind the top one. */
function WxAlertBanner({ alert }: { alert: Record<string, unknown> }): ReactNode {
  const tone = alert.tone === "warning" ? "warning" : alert.tone === "watch" ? "watch" : "advisory";
  const event = String(alert.event ?? "");
  const headline = String(alert.headline ?? "");
  const more = wxNum(alert.more);
  return (
    <div className={`tv-wx-alert ${tone}`}>
      <svg viewBox="0 0 24 24" className="tv-wx-alert-svg" aria-hidden="true">
        <path d="M10.3 3.3 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.3a2 2 0 0 0-3.4 0z" />
        <path d="M12 9v4M12 17h.01" />
      </svg>
      <div>
        <b>{event}</b>
        {more > 0 && <span className="tv-wx-alert-more"> · +{more} more</span>}
        {headline && <span className="tv-wx-alert-head"> — {headline}</span>}
      </div>
    </div>
  );
}

function WeatherCard({ data }: ViewProps): ReactNode {
  const place = String(data.place ?? "");
  const asOf = typeof data.as_of === "string" ? data.as_of : "";
  const tz = typeof data.tz === "string" ? data.tz : "";
  const now = (data.now ?? {}) as Record<string, unknown>;
  const cond = wxCond(now.cond);
  const day = now.is_day !== false;
  const label = typeof now.label === "string" ? now.label : "";
  const hi = wxNum(data.hi_f);
  const lo = wxNum(data.lo_f);
  const wind = wxNum(now.wind_mph);
  const windDir = typeof now.wind_dir === "string" ? now.wind_dir : "";
  const hours: WxHour[] = (Array.isArray(data.hours) ? data.hours : []).map((h, i) => {
    const row = (h ?? {}) as Record<string, unknown>;
    return {
      label: i === 0 ? "Now" : String(row.label ?? ""),
      temp_f: wxNum(row.temp_f),
      cond: wxCond(row.cond),
      is_day: row.is_day !== false,
      pop: wxNum(row.pop),
    };
  });
  const days: WxDay[] = (Array.isArray(data.days) ? data.days : []).map((d) => {
    const row = (d ?? {}) as Record<string, unknown>;
    return {
      label: String(row.label ?? ""),
      cond: wxCond(row.cond),
      hi_f: wxNum(row.hi_f),
      lo_f: wxNum(row.lo_f),
      feels_hi_f: wxNum(row.feels_hi_f),
      pop: wxNum(row.pop),
    };
  });
  const week = data.range === "week" && days.length > 0;
  const when = [asOf, tz].filter(Boolean).join(" ");
  const feels = wxNum(now.feels_f);
  const feelsHi = wxNum(now.feels_hi_f);
  // The day's peak feels-like earns its own callout when it clears the warn line AND
  // runs meaningfully above where it feels now — the heat the raw high hides (at dawn
  // "feels 88°" reads mild on a day the afternoon heat index tops 110°). The card owns
  // this tone decision, not the model (DESIGN.md: components express tone, never colors).
  const heatPeak = feelsHi >= WX_HEAT_F && feelsHi - feels >= 3 ? feelsHi : 0;
  const alert =
    data.alert && typeof data.alert === "object" ? (data.alert as Record<string, unknown>) : null;

  return (
    <div className="tv-wx">
      <div className="tv-wx-cap">
        weather{place ? ` · ${place}` : ""}
        {week ? " · 7-day" : ""}
      </div>
      {alert && <WxAlertBanner alert={alert} />}
      <div className="tv-wx-hero">
        <div className="tv-wx-glyph">
          <WeatherGlyph cond={cond} day={day} />
        </div>
        <div className="tv-wx-main">
          {when && <div className="tv-wx-when">{when}</div>}
          <div className="tv-wx-temp">
            {wxNum(now.temp_f)}
            <span className="tv-wx-deg">°F</span>
          </div>
          <div className="tv-wx-sub">
            {label}
            {label && " · "}
            <span className={`tv-wx-feels${feels >= WX_HEAT_F ? " hot" : ""}`}>feels {feels}°</span>
          </div>
        </div>
        <div className="tv-wx-hilo">
          <b>H {hi}°</b>
          <br />L {lo}°
          {wind > 0 && (
            <>
              <br />
              <span className="tv-wx-wind">
                {windDir} {wind} mph
              </span>
            </>
          )}
        </div>
      </div>
      {heatPeak > 0 && (
        <div className="tv-wx-heat">
          <HeatGlyph />
          Feels like up to {heatPeak}° today
        </div>
      )}
      {week ? (
        <DailyList days={days} />
      ) : (
        hours.length > 0 && (
          <div className="tv-wx-strip">
            {hours.map((h, i) => (
              // Positional forecast rows have no stable id; the hour label + index key it.
              <div className={`tv-wx-hr${i === 0 ? " now" : ""}`} key={`${h.label}-${i}`}>
                <div className="tv-wx-ht">{h.label}</div>
                <WeatherGlyph cond={h.cond} day={h.is_day} />
                <div className="tv-wx-htemp">{h.temp_f}°</div>
                <div className={`tv-wx-pop${h.pop > 0 ? "" : " none"}`}>
                  <DropGlyph />
                  {h.pop}%
                </div>
              </div>
            ))}
          </div>
        )
      )}
    </div>
  );
}

/** The neutral roster tag for a child persona. The corpus twins (research_library /
 * review_library) read as their base role — the fan already labels its source elsewhere,
 * so the row stays scannable (DEEP_RESEARCH_VIDEO_SOURCES_PLAN.md). */
function personaTag(persona: string): string {
  if (persona === "research_library") return "research";
  if (persona === "review_library") return "review";
  return persona;
}

/** The sub-agent fan result (docs/archive/SUBAGENT_SPAWNING_PLAN.md, Wave S3.2): a neutral
 * roster card — a ran/failed roll-up plus one line per child (label, neutral persona
 * tag, ✓/✕, summary). Data: `{ran, failed, children: [{label, persona, ok, summary}]}`.
 * Standard tool-view frame, never a bespoke green panel; color stays on the marks
 * (green=ok, rose=failed). This is the persisted (reopened-transcript) stand-in for the
 * live in-chat accordion; like it, each child's summary is COLLAPSED behind its row
 * (tap to expand) so the card never dumps every full comment, and a failed child opens
 * itself so the error is visible without a tap. */
// The "open in its own session" glyph on each synthesis row — an arrow leaving a frame,
// the conventional "open elsewhere" mark. Neutral stroke; the theme owns the color.
function OpenSessionIcon(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <path d="M14 4h6v6" />
      <path d="M20 4l-8 8" />
      <path d="M19 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5" />
    </svg>
  );
}

// Report-action glyphs (deep_research_report header): copy → check on success, download.
function CopyIcon(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V5a2 2 0 0 1 2-2h8" />
    </svg>
  );
}
function CheckIcon(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="M5 13l4 4 10-11" />
    </svg>
  );
}
function DownloadIcon(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      <path d="M12 4v11" />
      <path d="M8 11l4 4 4-4" />
      <path d="M5 19h14" />
    </svg>
  );
}

function SubagentSynthesis({ data, onOpenSession }: ViewProps): ReactNode {
  const ran = typeof data.ran === "number" ? data.ran : 0;
  const failed = typeof data.failed === "number" ? data.failed : 0;
  const skipped = typeof data.skipped === "number" ? data.skipped : 0;
  const truncated = data.truncated === true;
  const rawChildren = Array.isArray(data.children) ? data.children : [];
  const clean = failed === 0 && skipped === 0 && !truncated;
  const [open, setOpen] = useState<Set<number>>(new Set());
  function toggle(i: number): void {
    setOpen((cur) => {
      const next = new Set(cur);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });
  }
  const rows = rawChildren.map((raw, i) => {
    const c = raw as Record<string, unknown>;
    return {
      i,
      ok: c.ok === true,
      label: String(c.label ?? ""),
      persona: String(c.persona ?? ""),
      summary: typeof c.summary === "string" ? c.summary : "",
      sessionId: typeof c.session_id === "string" ? c.session_id : "",
      // A builder's (or helper's) desk files, "desk/x.html (version 6, 34 KB)" each.
      desk: Array.isArray(c.desk) ? c.desk.filter((x): x is string => typeof x === "string") : [],
      // The skip and wave fields come only from chats that ran the staged fan removed in
      // JERV_PLANS_AND_TASKS_PLAN P4; kept so those transcripts still render as they ran.
      skipped: c.skipped === true,
      skipReason: typeof c.skip_reason === "string" ? c.skip_reason : "",
      wave: typeof c.wave === "number" ? c.wave : 0,
      fedFrom: Array.isArray(c.fed_from)
        ? c.fed_from.filter((x): x is string => typeof x === "string")
        : [],
    };
  });
  // A staged (feeding-waves) fan groups its roster by wave and shows feed edges; a
  // flat fan (no wave/feed data) renders as a single ungrouped list, unchanged.
  const staged = rows.some((r) => r.wave > 0 || r.fedFrom.length > 0);
  const maxWave = rows.reduce((m, r) => Math.max(m, r.wave), 0);

  const renderRow = (r: (typeof rows)[number]): ReactNode => {
    const mark = r.skipped ? "⊘" : r.ok ? "✓" : "✕";
    const markCls = r.skipped ? " skip" : r.ok ? "" : " bad";
    // A failure auto-expands its error; a skip shows its reason inline; a success stays
    // collapsed behind its row.
    const isOpen = open.has(r.i) || (!r.ok && !r.skipped);
    return (
      <div className="tv-syn-child" key={r.i}>
        {/* The toggle and the open-session link are SIBLING buttons in a flex row
            (never a button-in-button), so each is its own tap target. */}
        <div className="tv-syn-rowwrap">
          <button
            type="button"
            className="tv-syn-row"
            onClick={() => toggle(r.i)}
            aria-expanded={isOpen}
          >
            <span className={`tv-syn-mark${markCls}`} aria-hidden="true">
              {mark}
            </span>
            <span className="tv-syn-clbl">{r.label}</span>
            <span className={`tv-syn-ptag${r.persona === "builder" ? " bld" : ""}`}>
              {personaTag(r.persona)}
            </span>
            {r.summary && !r.skipped && (
              <span className="tv-syn-car" aria-hidden="true">
                {isOpen ? "▾" : "▸"}
              </span>
            )}
          </button>
          {/* Deep-link this row to the sub-agent's own session (its full transcript),
              only when both a handler and a session id are present. A skip has none. */}
          {onOpenSession && r.sessionId && (
            <button
              type="button"
              className="tv-syn-open"
              title="Open sub-agent session"
              aria-label={`Open ${r.label || "sub-agent"} session`}
              onClick={() => onOpenSession(r.sessionId)}
            >
              <OpenSessionIcon />
            </button>
          )}
        </div>
        {/* The feed edge, as text (never a drawn cross-group connector) — Direction 1. */}
        {r.fedFrom.length > 0 && <div className="tv-syn-fed">← fed by {r.fedFrom.join(", ")}</div>}
        {r.desk.length > 0 && (
          <ul className="tv-syn-desk" aria-label={`${r.label || "Sub-agent"}'s desk files`}>
            {r.desk.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        )}
        {r.skipped ? (
          <div className="tv-syn-skip">skipped — {r.skipReason}</div>
        ) : (
          isOpen && r.summary && <div className="tv-syn-sum">{r.summary}</div>
        )}
      </div>
    );
  };

  return (
    <div className={`tv-syn${clean ? "" : " has-fail"}`}>
      <div className="tv-syn-head">
        <span className={`tv-syn-ic${clean ? "" : " bad"}`} aria-hidden="true">
          {clean ? "✓" : "✕"}
        </span>
        <span>
          {truncated ? (
            // A child can be cut off by its step cap, wall-clock, or token budget — the
            // exact reason rides in each child's own summary, so the header stays generic
            // rather than claiming one cause (it used to always say "budget").
            "Partial synthesis — research truncated"
          ) : (
            <>
              Synthesized from {ran - failed} of {ran}
              {failed > 0 ? ` · ${failed} failed` : ""}
              {skipped > 0 ? ` · ${skipped} skipped` : ""}
            </>
          )}
        </span>
      </div>
      {staged
        ? Array.from({ length: maxWave + 1 }, (_unused, w) => {
            const wrows = rows.filter((r) => r.wave === w);
            if (wrows.length === 0) return null;
            const personas = [...new Set(wrows.map((r) => r.persona))].join(", ");
            return (
              // biome-ignore lint/suspicious/noArrayIndexKey: waves render in stable order
              <div className="tv-syn-wave" key={w}>
                <div className="tv-syn-wh">
                  Wave {w + 1} · {personas}
                  {w > 0 ? ` — fed by wave ${w}` : ""}
                </div>
                {wrows.map(renderRow)}
              </div>
            );
          })
        : rows.map(renderRow)}
    </div>
  );
}

/** The deep_research run's report (docs/plans/DEEP_RESEARCH_TOOL_PLAN.md, Wave D3): the
 * synthesized report Markdown, a provenance strip (complexity, source count, rounds, and
 * the revised / coverage-limited / truncated flags), and a collapsible sub-agent roster
 * whose rows deep-link to each child's own session on reopen. Data-only: the report
 * Markdown came from the synthesizer over the escaped-envelope findings (never
 * model-authored markup — it renders through <Markdown>, the same path as an assistant
 * turn), and every count is derived from DB-run state. The `[^n]` footnotes render as the
 * report's own numbered chips (its `## Sources` section maps them); the flags are enum
 * tones the theme colors, never a model-sent color (DESIGN.md). */
/** The `deepest_run` view: a live/finished background deepest run (DEEPEST_RESEARCH_TOOL_PLAN.md,
 * R8; GUI gate variant A). Maps the run-state payload to `DeepestRunCard` — the backgrounded
 * deep_research timeline. Data-only (I-1): every field comes from the run's checkpoint, never
 * model prose; the finished report renders through the separate `deep_research_report` view. */
function DeepestRun({ data }: ViewProps): ReactNode {
  const d = data as {
    round?: number;
    sources?: number;
    coverage?: string;
    elapsed?: string;
    status?: string;
    step?: number;
    label?: string;
  };
  const status: "running" | "done" | "failed" =
    d.status === "done" || d.status === "failed" ? d.status : "running";
  const tool: ToolActivity = {
    id: "deepest",
    name: "deepest_research",
    progress: { step: typeof d.step === "number" ? d.step : 0, total: 0, label: d.label ?? "" },
  };
  return (
    <DeepestRunCard
      run={{
        round: d.round ?? 0,
        sources: d.sources ?? 0,
        coverageLabel: d.coverage ?? "in progress",
        elapsedLabel: d.elapsed ?? "",
        status,
      }}
      tool={tool}
    />
  );
}

function DeepResearchReport({ data, onOpenSession, readAloud }: ViewProps): ReactNode {
  const question = typeof data.question === "string" ? data.question : "";
  const complexity = typeof data.complexity === "string" ? data.complexity : "";
  const reportMd = typeof data.report_md === "string" ? data.report_md : "";
  const subAgents = typeof data.sub_agents === "number" ? data.sub_agents : 0;
  const rounds = typeof data.rounds === "number" ? data.rounds : 1;
  const analyzed = data.analyzed === true;
  const revised = data.revised === true;
  const coverageLimited = data.coverage_limited === true;
  const truncated = data.truncated === true;
  // The source the run drew from. `web` (default) is implicit — only a library-scoped run
  // is badged (DEEP_RESEARCH_VIDEO_SOURCES_PLAN.md).
  const sourceMode = typeof data.source_mode === "string" ? data.source_mode : "web";
  const sourceLabel =
    sourceMode === "library"
      ? "video library"
      : sourceMode === "library_first"
        ? "library + web"
        : "";
  const children = Array.isArray(data.children) ? data.children : [];
  const [openRoster, setOpenRoster] = useState(false);
  // The report can be long, so it collapses by default — the question + provenance chips
  // stay visible and the body opens on tap. Copy / download act on the raw Markdown.
  const [openReport, setOpenReport] = useState(false);
  const [copied, setCopied] = useState(false);
  const copyTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => clearTimeout(copyTimer.current ?? undefined), []);

  function copyReport(): void {
    void navigator.clipboard?.writeText(reportMd);
    setCopied(true);
    clearTimeout(copyTimer.current ?? undefined);
    copyTimer.current = setTimeout(() => setCopied(false), 1500);
  }
  function downloadReport(): void {
    const slug =
      (question || "research-report")
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-+|-+$/g, "")
        .slice(0, 60) || "research-report";
    const blob = new Blob([reportMd], { type: "text/markdown" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${slug}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  // The report's `[^n]` markers map positionally to this global source registry, so each
  // renders as a tappable favicon citation (the same standard jerv's web answers use).
  // The URLs came from the sub-agents' tool calls, never model prose (invariant #9).
  const cites: CiteTarget[] = (Array.isArray(data.web_sources) ? data.web_sources : []).map(
    (raw): CiteTarget => {
      const w = (raw ?? {}) as Record<string, unknown>;
      return { kind: "web", url: String(w.url ?? ""), title: String(w.title ?? "") };
    },
  );

  // A report jerv wrote by working a plan (`save_report`) rather than the pipeline: no
  // complexity grade and no rounds, and its count is the pages it cites.
  const fromPlan = complexity === "plan";
  const chips = [
    fromPlan ? "" : complexity,
    sourceLabel,
    `${subAgents} source${subAgents === 1 ? "" : "s"}`,
    fromPlan ? "" : `${rounds} round${rounds === 1 ? "" : "s"}`,
    analyzed ? "cross-checked" : "",
    revised ? "revised" : "",
  ].filter(Boolean);

  return (
    <div className="tv-dr">
      <div className="tv-dr-head">
        <span className="tv-dr-cap">{fromPlan ? "research plan" : "deep research"}</span>
        {question && <span className="tv-dr-q">{question}</span>}
        {reportMd && (
          <div className="tv-dr-actions">
            <button
              type="button"
              className={`tv-dr-act${copied ? " done" : ""}`}
              onClick={copyReport}
              aria-label={copied ? "Copied" : "Copy report Markdown"}
              title={copied ? "Copied" : "Copy Markdown"}
            >
              {copied ? <CheckIcon /> : <CopyIcon />}
            </button>
            <button
              type="button"
              className="tv-dr-act"
              onClick={downloadReport}
              aria-label="Download report as Markdown"
              title="Download .md"
            >
              <DownloadIcon />
            </button>
          </div>
        )}
      </div>
      {/* The drive-mode player (docs/mocks/research-drive-play/, C2): big play/pause and
          story-by-story skip, so the brief can be played in the car. A distinct key from
          the turn so playing the report doesn't collide with the turn's audio. */}
      {reportMd && readAloud && (
        <ReportPlayer
          playKey={`dr-report:${question}`}
          reportMd={reportMd}
          readAloud={readAloud}
          title={question}
        />
      )}
      <div className="tv-dr-chips">
        {chips.map((c) => (
          <span className="tv-dr-chip" key={c}>
            {c}
          </span>
        ))}
        {coverageLimited && <span className="tv-dr-chip warn">coverage limited</span>}
        {truncated && <span className="tv-dr-chip warn">truncated</span>}
      </div>
      {reportMd && (
        <>
          <button
            type="button"
            className="tv-dr-rtoggle tv-dr-report-toggle"
            aria-expanded={openReport}
            onClick={() => setOpenReport((v) => !v)}
          >
            <span aria-hidden="true">{openReport ? "▾" : "▸"}</span>{" "}
            {openReport ? "Hide report" : "Show report"}
          </button>
          {openReport && (
            <div className="tv-dr-report">
              <Markdown text={reportMd} cites={cites} harmonyCitations />
            </div>
          )}
        </>
      )}
      {children.length > 0 && (
        <div className="tv-dr-roster">
          <button
            type="button"
            className="tv-dr-rtoggle"
            aria-expanded={openRoster}
            onClick={() => setOpenRoster((v) => !v)}
          >
            <span aria-hidden="true">{openRoster ? "▾" : "▸"}</span> {children.length} sub-agent
            {children.length === 1 ? "" : "s"}
          </button>
          {openRoster && (
            <div className="tv-dr-rlist">
              {children.map((raw, i) => {
                const c = (raw ?? {}) as Record<string, unknown>;
                const label = String(c.label ?? "");
                const persona = String(c.persona ?? "");
                const ok = c.ok === true;
                const sessionId = typeof c.session_id === "string" ? c.session_id : "";
                return (
                  <div className="tv-syn-rowwrap tv-dr-row" key={sessionId || i}>
                    <span className="tv-syn-row">
                      <span className={`tv-syn-mark${ok ? "" : " bad"}`} aria-hidden="true">
                        {ok ? "✓" : "✕"}
                      </span>
                      <span className="tv-syn-clbl">{label}</span>
                      <span className="tv-syn-ptag">{personaTag(persona)}</span>
                    </span>
                    {onOpenSession && sessionId && (
                      <button
                        type="button"
                        className="tv-syn-open"
                        title="Open sub-agent session"
                        aria-label={`Open ${label || "sub-agent"} session`}
                        onClick={() => onOpenSession(sessionId)}
                      >
                        <OpenSessionIcon />
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// --- hurricane_card --------------------------------------------------------
// jerv's tabbed active-tropical-cyclone view (docs/reference/DESIGN.md "hurricane_card
// tool-view"; build plan docs/archive/HURRICANE_TABS_PLAN.md). Data-only slots;
// `kind`/`cat`/`proximity`/`alert.level`/`level` are closed enums the component maps to
// a glyph + tone — the model never sends a glyph, icon, or color. The `alert` slot is
// the ONLY watch/warning surface (NWS-sourced); a real warning is the one case the
// danger/rose banner shows. The Track tab draws the storm on real map tiles (the on-box
// /api/tiles proxy) from `{lat, lon}` slots — the public NHC track + cone plus the
// city-center `you` pin (the scoped #9 relaxation, see backend hurricanetools.py). The
// only URL is `nhc_url`, the storm's public NHC graphics page. Upstream text (alert
// headline) renders as escaped text content only.

type HuKind =
  | "hurricane"
  | "typhoon"
  | "tropical-storm"
  | "tropical-depression"
  | "subtropical-storm"
  | "subtropical-depression"
  | "post-tropical"
  | "potential"
  | "low"
  | "cyclone";
const HU_KIND_LABEL: Record<HuKind, string> = {
  hurricane: "Hurricane",
  typhoon: "Typhoon",
  "tropical-storm": "Tropical Storm",
  "tropical-depression": "Tropical Depression",
  "subtropical-storm": "Subtropical Storm",
  "subtropical-depression": "Subtropical Depression",
  "post-tropical": "Post-Tropical",
  potential: "Potential Cyclone",
  low: "Tropical Low",
  cyclone: "Cyclone",
};
function huKind(value: unknown): HuKind {
  return typeof value === "string" && value in HU_KIND_LABEL ? (value as HuKind) : "cyclone";
}
type HuLevel = "low" | "moderate" | "high" | "extreme";
function huLevel(value: unknown): HuLevel {
  return value === "moderate" || value === "high" || value === "extreme" ? value : "low";
}

interface HuTimelineCell {
  label: string;
  wind_mph: number;
  gust_mph: number;
  rain_in: number;
  peak: boolean;
}
function huPoint(value: unknown): HuGeoPoint | null {
  const o = (value ?? {}) as Record<string, unknown>;
  const lat = Number(o.lat);
  const lon = Number(o.lon);
  return Number.isFinite(lat) && Number.isFinite(lon) ? { lat, lon } : null;
}

/** The cyclone spiral, drawn inline (no fetched icons, #9). */
function HurricaneGlyph(): ReactNode {
  return (
    <svg viewBox="0 0 24 24" className="tv-hu-svg" aria-hidden="true">
      <path d="M12 2a10 10 0 0 1 8 4c-3 0-5 1-6 3M12 22a10 10 0 0 1-8-4c3 0 5-1 6-3M22 12a10 10 0 0 1-4 8c0-3-1-5-3-6M2 12a10 10 0 0 1 4-8c0 3 1 5 3 6" />
      <circle cx="12" cy="12" r="2.3" />
    </svg>
  );
}

/** The official NWS alert banner — the only watch/warning surface. A `warning` reads
 * the rose danger tone; a `watch` reads amber. The event + headline are NWS strings
 * rendered as escaped text content (never markup, #9). */
function HuAlertBanner({ alert }: { alert: Record<string, unknown> }): ReactNode {
  const level = alert.level === "warning" ? "warning" : "watch";
  const event = String(alert.event ?? "");
  const headline = String(alert.headline ?? "");
  return (
    <div className={`tv-hu-alert ${level}`}>
      <svg viewBox="0 0 24 24" className="tv-hu-alert-svg" aria-hidden="true">
        <path d="M10.3 3.3 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.3a2 2 0 0 0-3.4 0z" />
        <path d="M12 9v4M12 17h.01" />
      </svg>
      <div>
        <b>{event}</b>
        {headline && <span className="tv-hu-alert-head"> — {headline}</span>}
      </div>
    </div>
  );
}

/** The Track tab: the storm on real map tiles (the on-box /api/tiles proxy) — the cone
 * polygon, the forecast path, its points (toned by category), and the city-center place
 * pin — pannable/zoomable via Leaflet. The map geometry arrives as `{lat, lon}` (the
 * scoped #9 relaxation); Leaflet frames it. */
function HuTrackMap({
  track,
  cone,
  you,
}: { track: HuTrackPointGeo[]; cone: HuGeoPoint[]; you: HuGeoPoint | null }): ReactNode {
  const hasPast = track.some((p) => p.past);
  const mapRef = useRef<HTMLDivElement>(null);
  // Memoize on the geometry's VALUE, not on the identity of the arrays carrying it.
  //
  // This said "the payload is immutable for the card's life" and depended on
  // [track, cone, you], which is true of the CONTENT and false of the identity: the
  // card rebuilds all three with `.flatMap` on every render, so they are new objects
  // each time. The memo therefore invalidated on every render, the effect below tore
  // the Leaflet map down and built a fresh one, and the owner's zoom and pan went with
  // it — about once a second, which is the surface's render cadence. A map you cannot
  // pan for a whole second is not a map.
  // Stringifying every render is far cheaper than rebuilding a Leaflet map, and the
  // memo then parses the signature back rather than closing over the arrays — so the
  // hook's only dependency really is the value, with nothing for a linter to disagree
  // with about what it depends on.
  const signature = JSON.stringify({ track, cone, you });
  const mapData = useMemo<HuMapData>(() => JSON.parse(signature) as HuMapData, [signature]);
  useEffect(() => {
    if (!mapRef.current) return;
    const handle = renderHurricaneMap(mapRef.current, mapData);
    // Leaflet mis-measures inside a just-shown tab (the pane was display:none until the
    // Track tab was selected); re-measure on the next frame so tiles fill the box.
    const t = setTimeout(() => handle.invalidate(), 60);
    return () => {
      clearTimeout(t);
      handle.destroy();
    };
  }, [mapData]);
  return (
    <div className="tv-hu-track">
      <div className="tv-hu-map" ref={mapRef} />
      <div className="tv-hu-track-legend">
        <span>
          <i className="tv-hu-dot fc" /> forecast
        </span>
        {hasPast && (
          <span>
            <i className="tv-hu-dot past" /> past
          </span>
        )}
        <span>
          <i className="tv-hu-dot cone" /> cone
        </span>
        {you && (
          <span>
            <i className="tv-hu-dot you" /> you
          </span>
        )}
      </div>
      {/* The map credit, carried here as a compact static line since the map's own
          Leaflet attribution banner is off (it overlapped the storm on a phone card). */}
      <div className="tv-hu-attr">{MAP_CREDIT}</div>
    </div>
  );
}

/** The Timeline tab: a finger-scrollable strip of wind/gust/rain cells (peak flagged),
 * plus the derived (approximate) tropical-storm/hurricane-force arrival labels. */
function HuTimeline({
  cells,
  arrival,
}: { cells: HuTimelineCell[]; arrival: Record<string, unknown> }): ReactNode {
  const ts = typeof arrival.ts_force === "string" ? arrival.ts_force : "";
  const hu = typeof arrival.hurricane_force === "string" ? arrival.hurricane_force : "";
  return (
    <div className="tv-hu-timeline">
      <div className="tv-hu-strip">
        {cells.map((c, i) => (
          // Positional cells have no stable id; label + index key them.
          <div className={`tv-hu-cell${c.peak ? " peak" : ""}`} key={`${c.label}-${i}`}>
            <div className="tv-hu-ct">{c.label}</div>
            <div className="tv-hu-cg">
              {c.gust_mph}
              <span> mph</span>
            </div>
            <div className="tv-hu-cw">{c.wind_mph} sust</div>
            <div className={`tv-hu-cr${c.rain_in > 0 ? "" : " none"}`}>{c.rain_in}″</div>
          </div>
        ))}
      </div>
      {(ts || hu) && (
        <div className="tv-hu-arrival">
          {ts && (
            <span>
              TS-force <b>{ts}</b>
            </span>
          )}
          {hu && (
            <span>
              Hurricane-force <b>{hu}</b>
            </span>
          )}
          <span className="tv-hu-approx">approx.</span>
        </div>
      )}
    </div>
  );
}

/** One Impact-grid cell with a value and a severity gauge toned by `level`. A cell
 * whose quantity has no hazard magnitude (e.g. movement) passes `gauge={false}` and
 * reads the neutral `info` tone instead of a meaningless bar. */
function HuImpactCell({
  label,
  value,
  sub,
  level,
  fill,
  gauge = true,
}: {
  label: string;
  value: string;
  sub: string;
  level: HuLevel | "info";
  fill: number;
  gauge?: boolean;
}): ReactNode {
  return (
    <div className={`tv-hu-icell lv-${level}`}>
      <div className="tv-hu-ik">{label}</div>
      <div className="tv-hu-iv">{value}</div>
      {sub && <div className="tv-hu-iq">{sub}</div>}
      {gauge && (
        <div className="tv-hu-gauge">
          <i style={{ width: `${Math.max(0, Math.min(100, fill))}%` }} />
        </div>
      )}
    </div>
  );
}

const HU_FILL: Record<HuLevel, number> = { low: 30, moderate: 55, high: 78, extreme: 95 };

/** The Impact tab: a 2×2 hazard grid (wind/surge/rain/timing) with a My-impact ⇄
 * Storm-stats toggle. "My impact" is the NWS-derived local forecast; "Storm stats" is
 * the storm's own vitals. */
function HuImpact({
  impact,
  storm,
}: { impact: Record<string, unknown>; storm: Record<string, unknown> }): ReactNode {
  const [view, setView] = useState<"impact" | "storm">("impact");
  const wind = (impact.wind ?? null) as Record<string, unknown> | null;
  const surge = (impact.surge ?? null) as Record<string, unknown> | null;
  const rain = (impact.rain ?? null) as Record<string, unknown> | null;
  const timing = (impact.timing ?? null) as Record<string, unknown> | null;

  const myImpact: ReactNode[] = [];
  if (wind) {
    const lv = huLevel(wind.level);
    myImpact.push(
      <HuImpactCell
        key="wind"
        label="Wind"
        value={`${wxNum(wind.mph)} mph`}
        sub={`gusts ${wxNum(wind.gust)}`}
        level={lv}
        fill={HU_FILL[lv]}
      />,
    );
  }
  if (surge) {
    const lv = huLevel(surge.level);
    myImpact.push(
      <HuImpactCell
        key="surge"
        label="Surge"
        value={String(surge.band ?? "")}
        sub="above ground"
        level={lv}
        fill={HU_FILL[lv]}
      />,
    );
  }
  if (rain) {
    const lv = huLevel(rain.level);
    myImpact.push(
      <HuImpactCell
        key="rain"
        label="Rain"
        value={`${wxNum(rain.in)}″`}
        sub="storm total"
        level={lv}
        fill={HU_FILL[lv]}
      />,
    );
  }
  if (timing) {
    const onset = typeof timing.onset === "string" ? timing.onset : "—";
    const peak = typeof timing.peak === "string" ? timing.peak : "—";
    const clear = typeof timing.clear === "string" ? timing.clear : "—";
    myImpact.push(
      <div className="tv-hu-icell lv-info tv-hu-timing" key="timing">
        <div className="tv-hu-ik">Timing</div>
        <div className="tv-hu-tsteps">
          <span>
            Onset<b>{onset}</b>
          </span>
          <span>
            Peak<b>{peak}</b>
          </span>
          <span>
            Eases<b>{clear}</b>
          </span>
        </div>
      </div>,
    );
  }

  // Storm-stats gauges are toned + filled from the backend-computed severity tiers
  // (sustained_level/gust_level/pressure_level), so the bar tracks the real storm;
  // movement is a heading, not a hazard magnitude, so it shows no gauge.
  const cat = typeof storm.cat === "string" ? storm.cat : "";
  const sLv = huLevel(storm.sustained_level);
  const gLv = huLevel(storm.gust_level);
  const pLv = huLevel(storm.pressure_level);
  const gust = wxNum(storm.gust_mph);
  const stormStats: ReactNode[] = [
    <HuImpactCell
      key="sus"
      label="Sustained"
      value={`${wxNum(storm.sustained_mph)} mph`}
      sub={cat ? `Category ${cat}` : HU_KIND_LABEL[huKind(storm.kind)]}
      level={sLv}
      fill={HU_FILL[sLv]}
    />,
    <HuImpactCell
      key="gust"
      label="Peak gust"
      value={gust > 0 ? `${gust} mph` : "—"}
      sub={gust > 0 ? "near the core" : "no forecast"}
      level={gust > 0 ? gLv : "low"}
      fill={gust > 0 ? HU_FILL[gLv] : 0}
    />,
    <HuImpactCell
      key="pres"
      label="Pressure"
      value={`${wxNum(storm.pressure_mb)} mb`}
      sub="central"
      level={pLv}
      fill={HU_FILL[pLv]}
    />,
    <HuImpactCell
      key="move"
      label="Movement"
      value={String(storm.moving ?? "—")}
      sub=""
      level="info"
      fill={0}
      gauge={false}
    />,
  ];

  return (
    <div className="tv-hu-impact">
      <PickOne
        label="Impact view"
        className="tv-hu-seg"
        value={view}
        onPick={setView}
        options={[
          { key: "impact", label: "My impact" },
          { key: "storm", label: "Storm stats" },
        ]}
      />
      <div className="tv-hu-grid">{view === "impact" ? myImpact : stormStats}</div>
    </div>
  );
}

type HuTab = "timeline" | "track" | "impact";

function HurricaneCard({ data }: ViewProps): ReactNode {
  const place = String(data.place ?? "");
  const asOf = typeof data.as_of === "string" ? data.as_of : "";
  const activeCount = wxNum(data.active_count);
  const storm = (data.storm ?? {}) as Record<string, unknown>;
  const name = String(storm.name ?? "");
  const kind = huKind(storm.kind);
  const cat = typeof storm.cat === "string" ? storm.cat : "";
  const sustained = wxNum(storm.sustained_mph);
  const gust = wxNum(storm.gust_mph);
  const pressure = wxNum(storm.pressure_mb);
  const moving = typeof storm.moving === "string" ? storm.moving : "";
  const distance = wxNum(data.distance_mi);
  const bearing = typeof data.bearing === "string" ? data.bearing : "";
  const alert = data.alert ? (data.alert as Record<string, unknown>) : null;
  const nhcUrl = typeof data.nhc_url === "string" ? safeHref(data.nhc_url) : undefined;
  const track: HuTrackPointGeo[] = (Array.isArray(data.track) ? data.track : []).flatMap((p) => {
    const pt = huPoint(p);
    if (!pt) return [];
    const row = (p ?? {}) as Record<string, unknown>;
    return [
      {
        ...pt,
        label: String(row.label ?? ""),
        cat: String(row.cat ?? ""),
        past: row.past === true,
      },
    ];
  });
  const cone: HuGeoPoint[] = (Array.isArray(data.cone) ? data.cone : []).flatMap((p) => {
    const pt = huPoint(p);
    return pt ? [pt] : [];
  });
  const you = huPoint(data.you);
  const timeline: HuTimelineCell[] = (Array.isArray(data.timeline) ? data.timeline : []).map(
    (c) => {
      const row = (c ?? {}) as Record<string, unknown>;
      return {
        label: String(row.label ?? ""),
        wind_mph: wxNum(row.wind_mph),
        gust_mph: wxNum(row.gust_mph),
        rain_in: Number.isFinite(Number(row.rain_in)) ? Number(row.rain_in) : 0,
        peak: row.peak === true,
      };
    },
  );
  const arrival = (data.arrival ?? {}) as Record<string, unknown>;
  const impact = (data.impact ?? {}) as Record<string, unknown>;

  const badge = cat ? `Cat ${cat}` : HU_KIND_LABEL[kind];
  const where = [distance > 0 ? `${distance} mi${bearing ? ` ${bearing}` : ""}` : "", moving]
    .filter(Boolean)
    .join(" · ");

  // Only offer a tab when its data is present (a `global`/out-of-coverage storm shows
  // the hero + Track only). Default to the most actionable available tab.
  const tabs: HuTab[] = [];
  if (timeline.length > 0) tabs.push("timeline");
  if (track.length > 0) tabs.push("track");
  // Offer Impact only when a slot actually carries content (the tab's render predicate),
  // so a keyed-but-empty `impact` never opens an empty grid.
  if (impact.wind || impact.surge || impact.rain || impact.timing) tabs.push("impact");
  const [tab, setTab] = useState<HuTab>(() => tabs[0] ?? "track");
  const active = tabs.includes(tab) ? tab : (tabs[0] ?? "track");

  return (
    <div className="tv-hu">
      <div className="tv-hu-cap">
        hurricane{place ? ` · ${place}` : ""}
        {activeCount > 1 ? ` · ${activeCount} active` : ""}
      </div>
      {alert && <HuAlertBanner alert={alert} />}
      <div className="tv-hu-hero">
        <div className="tv-hu-glyph">
          <HurricaneGlyph />
        </div>
        <div className="tv-hu-main">
          <div className="tv-hu-name">
            {name}
            <span className="tv-hu-badge">{badge}</span>
          </div>
          {where && <div className="tv-hu-where">{where}</div>}
          {asOf && <div className="tv-hu-when">as of {asOf}</div>}
        </div>
        <div className="tv-hu-vitals">
          {sustained > 0 && (
            <>
              <b>{sustained}</b> mph
            </>
          )}
          {gust > 0 && <div className="tv-hu-pres">gusts {gust}</div>}
          {pressure > 0 && <div className="tv-hu-pres">{pressure} mb</div>}
        </div>
      </div>

      {tabs.length > 0 && (
        <>
          <fieldset className="seg-row tv-hu-tabs" aria-label="Storm views">
            {tabs.map((t) => (
              <button
                type="button"
                key={t}
                aria-pressed={active === t}
                className={`seg${active === t ? " seg-on" : ""}`}
                onClick={() => setTab(t)}
              >
                {t === "timeline" ? "Timeline" : t === "track" ? "Track" : "Impact"}
              </button>
            ))}
          </fieldset>
          {active === "timeline" && <HuTimeline cells={timeline} arrival={arrival} />}
          {active === "track" && <HuTrackMap track={track} cone={cone} you={you} />}
          {active === "impact" && <HuImpact impact={impact} storm={storm} />}
        </>
      )}

      <div className="tv-hu-foot">
        {alert
          ? "Official NWS alert shown. Surge is a banded estimate and timing is approximate — follow official orders to evacuate."
          : "Storm position & forecast track. For watches, warnings & evacuation, check NWS/NHC and local emergency management."}
        {nhcUrl && (
          <a className="tv-hu-nhc" href={nhcUrl} target="_blank" rel="noopener noreferrer">
            National Hurricane Center forecast ↗
          </a>
        )}
      </div>
    </div>
  );
}

// --- chart & lab_chart -----------------------------------------------------
// The interactive time-series card (DESIGN.md "chart & lab_chart tool-views",
// variant C — tabbed multi-view). Data-only slots (#1/#9): the model fills numbers
// and a closed `flag` enum; the component owns the palette (steel = general, rose =
// health) and the zoom/pan interaction (InteractiveChart). `chart` is the generic
// series; `lab_chart` adds a reference band + abnormal-flag toning + a Range tab.

const POINT_FLAGS = new Set<PointFlag>(["normal", "low", "high", "critical"]);
function pointFlag(value: unknown): PointFlag {
  return typeof value === "string" && POINT_FLAGS.has(value as PointFlag)
    ? (value as PointFlag)
    : "normal";
}

interface CardPoint extends ChartPoint {
  note?: string;
}

function parsePoints(value: unknown): CardPoint[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((p): CardPoint => {
      const o = (p ?? {}) as Record<string, unknown>;
      return {
        x: Number(o.x),
        y: Number(o.y),
        flag: pointFlag(o.flag),
        ...(typeof o.note === "string" ? { note: o.note } : {}),
      };
    })
    .filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y))
    .sort((a, b) => a.x - b.x);
}

function fmtNum(v: number): string {
  return Number.isInteger(v) ? String(v) : String(Math.round(v * 100) / 100);
}
function fmtLong(x: number): string {
  const d = new Date(x);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}
function flagLabel(f: PointFlag): string {
  return f === "normal" ? "in range" : f;
}

type CardTab = "trend" | "table" | "range" | "stats";

/** Read the y-scale from the payload, defaulting to the data's own min/max with headroom. */
function readYScale(
  data: Record<string, unknown>,
  pts: CardPoint[],
): {
  min: number;
  max: number;
  ticks: number[];
} {
  const y = (data.y ?? {}) as Record<string, unknown>;
  const ys = pts.map((p) => p.y);
  const dMin = Math.min(...ys);
  const dMax = Math.max(...ys);
  // Pad so a flat (all-equal) series still spans a nonzero range — otherwise
  // min===max and the plot divides by zero (NaN coordinates, a blank chart).
  const pad = (dMax - dMin) * 0.1 || Math.abs(dMax) * 0.1 || 1;
  const min = Number.isFinite(Number(y.min)) ? Number(y.min) : Math.floor(dMin - pad);
  const maxRaw = Number.isFinite(Number(y.max)) ? Number(y.max) : Math.ceil(dMax + pad);
  // Guarantee a positive span even if a producer hands us y.min === y.max.
  const max = maxRaw > min ? maxRaw : min + 1;
  const ticks = Array.isArray(y.ticks) ? y.ticks.map(Number).filter((t) => Number.isFinite(t)) : [];
  return { min, max, ticks: ticks.length ? ticks : [min, (min + max) / 2, max].map(Math.round) };
}

function ReadoutLine({
  point,
  unit,
  band,
}: {
  point: CardPoint;
  unit: string;
  band: RefBandData | null;
}): ReactNode {
  return (
    <div className="tv-cc-readout">
      <span className="tv-cc-rd">{fmtLong(point.x)}</span>
      <span className="tv-cc-rv">
        <b>{fmtNum(point.y)}</b> {unit}
        {band ? ` · ref ${fmtNum(band.lo)}–${fmtNum(band.hi)}` : ""}
        {point.note ? (
          <>
            {" · "}
            <span className="tv-cc-cite">{point.note}</span>
          </>
        ) : null}
      </span>
      {band && (
        <span className={`tv-cc-rf fl-${point.flag ?? "normal"}`}>
          {flagLabel(point.flag ?? "normal")}
        </span>
      )}
    </div>
  );
}

interface RefBandData {
  lo: number;
  hi: number;
  label: string;
}
function readRefBand(data: Record<string, unknown>): RefBandData | null {
  const r = data.ref as Record<string, unknown> | undefined;
  if (!r) return null;
  const lo = Number(r.lo);
  const hi = Number(r.hi);
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return null;
  return {
    lo,
    hi,
    label: typeof r.label === "string" ? r.label : `reference ${fmtNum(lo)}–${fmtNum(hi)}`,
  };
}

/** The Range tab (lab): each recent reading gauged against the reference band. */
function RangeView({
  pts,
  unit,
  band,
}: {
  pts: CardPoint[];
  unit: string;
  band: RefBandData;
}): ReactNode {
  const axMin = Math.min(band.lo * 0.8, Math.min(...pts.map((p) => p.y)));
  const axMax = Math.max(band.hi * 1.05, Math.max(...pts.map((p) => p.y)));
  const span = axMax - axMin || 1;
  const pos = (v: number) => `${((v - axMin) / span) * 100}%`;
  const recent = pts.slice(-6).reverse();
  return (
    <div className="tv-cc-range">
      <div className="tv-cc-range-axis">
        <span>{fmtNum(axMin)}</span>
        <span>{band.label}</span>
        <span>{fmtNum(axMax)}</span>
      </div>
      {recent.map((p, i) => (
        // Composite key: two draws could share a timestamp; x alone isn't unique.
        <div className="tv-cc-gauge-row" key={`${p.x}-${i}`}>
          <div className="tv-cc-gauge-head">
            <span className="tv-cc-gauge-date">{fmtLong(p.x)}</span>
            <span className="tv-cc-gauge-val">
              <b>{fmtNum(p.y)}</b> {unit}
            </span>
            <span className={`tv-cc-gauge-flag fl-${p.flag ?? "normal"}`}>
              {flagLabel(p.flag ?? "normal")}
            </span>
          </div>
          <div className="tv-cc-gauge-track">
            <span
              className="tv-cc-gauge-band"
              style={{ left: pos(band.lo), right: `calc(100% - ${pos(band.hi)})` }}
            />
            <span className={`tv-cc-gauge-mark ${p.flag ?? "normal"}`} style={{ left: pos(p.y) }} />
          </div>
        </div>
      ))}
    </div>
  );
}

/** The Stats tab (generic): current / change / min / max / average. */
function StatsView({ pts, unit }: { pts: CardPoint[]; unit: string }): ReactNode {
  const ys = pts.map((p) => p.y);
  const first = ys[0] ?? 0;
  const last = ys[ys.length - 1] ?? 0;
  const change = Math.round((last - first) * 100) / 100;
  const avg = Math.round((ys.reduce((a, b) => a + b, 0) / ys.length) * 100) / 100;
  const stats: { label: string; value: string }[] = [
    { label: "current", value: `${fmtNum(last)} ${unit}` },
    { label: "change", value: `${change > 0 ? "+" : ""}${fmtNum(change)} ${unit}` },
    { label: "min", value: `${fmtNum(Math.min(...ys))} ${unit}` },
    { label: "max", value: `${fmtNum(Math.max(...ys))} ${unit}` },
    { label: "average", value: `${fmtNum(avg)} ${unit}` },
    { label: "readings", value: String(pts.length) },
  ];
  return (
    <div className="tv-cc-stats">
      {stats.map((s) => (
        <div className="tv-cc-stat" key={s.label}>
          <div className="tv-cc-stat-v">{s.value}</div>
          <div className="tv-cc-stat-l">{s.label}</div>
        </div>
      ))}
    </div>
  );
}

function ChartTable({
  pts,
  unit,
  band,
}: { pts: CardPoint[]; unit: string; band: RefBandData | null }): ReactNode {
  return (
    <table className="tv-cc-tbl">
      <thead>
        <tr>
          <th>Date</th>
          <th>Value</th>
          {band && <th>Ref</th>}
          {band && <th>Flag</th>}
          <th>Source</th>
        </tr>
      </thead>
      <tbody>
        {pts
          .slice()
          .reverse()
          .map((p, i) => (
            // Composite key: two draws could share a timestamp; x alone isn't unique.
            <tr
              key={`${p.x}-${i}`}
              className={p.flag === "critical" ? "crit" : p.flag && p.flag !== "normal" ? "ab" : ""}
            >
              <td>{fmtLong(p.x)}</td>
              <td>
                <b>{fmtNum(p.y)}</b> {unit}
              </td>
              {band && <td>{`${fmtNum(band.lo)}–${fmtNum(band.hi)}`}</td>}
              {band && (
                <td>
                  <span className={`fl-${p.flag ?? "normal"}`}>
                    {p.flag && p.flag !== "normal" ? p.flag : "—"}
                  </span>
                </td>
              )}
              <td className="tv-cc-cite">{p.note ?? "—"}</td>
            </tr>
          ))}
      </tbody>
    </table>
  );
}

/** A named line in a multi-series `chart`. `key` picks its color (s0..s5). */
interface LineSeries {
  label: string;
  key: number;
  points: CardPoint[];
}

/** Read every series (not just the first) as colored lines. A single-series payload
 * yields one entry; the color key is the payload's `key` clamped to the palette. */
function parseSeriesList(data: Record<string, unknown>): LineSeries[] {
  const raw = Array.isArray(data.series) ? (data.series as Record<string, unknown>[]) : [];
  return raw
    .map((s, i) => {
      const o = s ?? {};
      return {
        label: typeof o.label === "string" ? o.label : `Series ${i + 1}`,
        key: Number.isFinite(Number(o.key)) ? ((Number(o.key) % 6) + 6) % 6 : i % 6,
        points: parsePoints(o.points),
      };
    })
    .filter((s) => s.points.length > 0);
}

/** The point of `pts` nearest x (for a shared-x readout across series). */
function pointAtX(pts: CardPoint[], x: number): CardPoint | null {
  let best: CardPoint | null = null;
  let bd = Number.POSITIVE_INFINITY;
  for (const p of pts) {
    const d = Math.abs(p.x - x);
    if (d < bd) {
      bd = d;
      best = p;
    }
  }
  return best;
}

/** Multi-series scrub readout: every line's value at the selected date. */
function MultiReadout({
  series,
  unit,
  selX,
}: {
  series: LineSeries[];
  unit: string;
  selX: number | null;
}): ReactNode {
  if (selX == null) {
    return (
      <div className="tv-cc-readout tv-bar-readout">
        {/* One sentence: split into the label and value columns it wrapped as two. */}
        <span className="tv-cc-rv">Tap a point to read every line at that date.</span>
      </div>
    );
  }
  return (
    <div className="tv-cc-readout tv-bar-readout">
      <span className="tv-cc-rd">{fmtLong(selX)}</span>
      <span className="tv-cc-rv">
        {series.map((s) => {
          const p = pointAtX(s.points, selX);
          return (
            <span className="tv-bar-chip" key={s.label}>
              <i className={`tv-bar-key s${s.key}`} />
              <b>{p ? fmtNum(p.y) : "—"}</b> {s.label}{" "}
            </span>
          );
        })}
        {unit ? `· ${unit}` : null}
      </span>
    </div>
  );
}

/** Multi-series table: one row per date, one column per line. */
function MultiTable({ series }: { series: LineSeries[] }): ReactNode {
  const xs = Array.from(new Set(series.flatMap((s) => s.points.map((p) => p.x)))).sort(
    (a, b) => b - a,
  );
  return (
    <table className="tv-cc-tbl tv-bar-tbl">
      <thead>
        <tr>
          <th>Date</th>
          {series.map((s) => (
            <th key={s.label} className="num">
              {s.label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {xs.map((x) => (
          // x is unique here — xs is the deduped union of every series' dates.
          <tr key={x}>
            <td>{fmtLong(x)}</td>
            {series.map((s) => {
              const p = s.points.find((pp) => pp.x === x);
              return (
                <td key={s.label} className="num">
                  {p ? <b>{fmtNum(p.y)}</b> : "—"}
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Multi-series stats: each line's latest value + net change. */
function MultiStats({ series }: { series: LineSeries[] }): ReactNode {
  return (
    <div className="tv-cc-stats tv-bar-stats">
      {series.map((s) => {
        const ys = s.points.map((p) => p.y);
        const first = ys[0] ?? 0;
        const last = ys.at(-1) ?? 0;
        const change = Math.round((last - first) * 100) / 100;
        return (
          <div className="tv-cc-stat" key={s.label}>
            <div className="tv-cc-stat-v">
              {fmtNum(last)}{" "}
              <small>
                {change > 0 ? "+" : ""}
                {fmtNum(change)}
              </small>
            </div>
            <div className="tv-cc-stat-l">{s.label}</div>
          </div>
        );
      })}
    </div>
  );
}

function ChartCard({ data }: ViewProps): ReactNode {
  const seriesList = useMemo(() => parseSeriesList(data), [data]);
  const multi = seriesList.length > 1;
  const pts = seriesList[0]?.points ?? [];
  const ref = multi ? null : readRefBand(data);
  const domain = data.domain === "health" ? "health" : "general";
  const unit = typeof data.unit === "string" ? data.unit : "";
  const title = typeof data.title === "string" ? data.title : ref ? "Lab result" : "Chart";
  // The y-scale spans EVERY series so no line clips off the top or bottom.
  const allPts = useMemo(() => seriesList.flatMap((s) => s.points), [seriesList]);
  const yScale = useMemo(() => readYScale(data, multi ? allPts : pts), [data, multi, allPts, pts]);
  const tabs: CardTab[] = ref ? ["trend", "table", "range"] : ["trend", "table", "stats"];
  const [tab, setTab] = useState<CardTab>("trend");
  const [sel, setSel] = useState<CardPoint | null>(() => pts.at(-1) ?? null);
  // New points (the card updated in place) start the readout on the newest again: a held
  // point from the old set may not be in the new one. Keyed on content, so the same points
  // read again leave a held point alone; set during render, so the chart sees it at once.
  const sig = pts.map((p) => `${p.x}:${p.y}:${p.flag ?? ""}:${p.note ?? ""}`).join(",");
  const [seen, setSeen] = useState(sig);
  if (seen !== sig) {
    setSeen(sig);
    setSel(pts.at(-1) ?? null);
  }

  const last = pts.at(-1);
  const first = pts[0];
  if (!last || !first) {
    return <div className="tv-cc-empty">No data to plot.</div>;
  }

  const delta = Math.round((last.y - first.y) * 100) / 100;
  const dir = delta > 0 ? "up" : delta < 0 ? "down" : "flat";
  const extraSeries = seriesList.slice(1).map((s) => ({
    points: s.points,
    keyIndex: s.key,
    label: s.label,
  }));

  return (
    <div className={`tv-cc dom-${domain}`}>
      <div className="tv-cc-cap">
        {ref ? "lab · " : ""}
        {title.toLowerCase()} · {multi ? `${seriesList.length} lines` : `${pts.length} points`}
      </div>
      {multi ? (
        <div className="tv-bar-legend">
          {seriesList.map((s) => (
            <span key={s.label}>
              <i className={`tv-bar-key s${s.key}`} /> {s.label}
            </span>
          ))}
        </div>
      ) : (
        <div className="tv-cc-head">
          <span className="tv-cc-now">{fmtNum(last.y)}</span>
          <span className="tv-cc-unit">{unit}</span>
          <span className={`tv-cc-delta ${dir}`}>
            {delta > 0 ? "▲" : delta < 0 ? "▼" : "—"} {fmtNum(Math.abs(delta))} {unit} since{" "}
            {fmtLong(first.x)}
          </span>
        </div>
      )}
      <div className="seg-row tv-cc-seg" role="tablist" aria-label={`${title} views`}>
        {tabs.map((t) => (
          <button
            type="button"
            key={t}
            role="tab"
            aria-selected={tab === t}
            className={`seg${tab === t ? " seg-on" : ""}`}
            onClick={() => setTab(t)}
          >
            {t === "trend" ? "Trend" : t === "table" ? "Table" : t === "range" ? "Range" : "Stats"}
          </button>
        ))}
      </div>
      {tab === "trend" && (
        <div className="tv-cc-trend">
          {multi ? (
            <MultiReadout series={seriesList} unit={unit} selX={sel?.x ?? null} />
          ) : (
            sel && <ReadoutLine point={sel} unit={unit} band={ref} />
          )}
          <InteractiveChart
            // Remount on (re)entering Trend so pointer listeners bind once and the view resets.
            key="trend"
            points={pts}
            y={yScale}
            domain={domain}
            kind={data.kind === "area" ? "area" : "line"}
            label={`${title} over time`}
            onScrub={(p) => setSel(p as CardPoint)}
            selectedX={sel?.x ?? null}
            {...(ref ? { refBand: ref } : {})}
            {...(multi ? { extraSeries } : {})}
          />
          <div className="tv-cc-hint">pinch or scroll to zoom · drag to pan · tap a point</div>
        </div>
      )}
      {tab === "table" &&
        (multi ? (
          <MultiTable series={seriesList} />
        ) : (
          <ChartTable pts={pts} unit={unit} band={ref} />
        ))}
      {tab === "range" && ref && <RangeView pts={pts} unit={unit} band={ref} />}
      {tab === "stats" &&
        (multi ? <MultiStats series={seriesList} /> : <StatsView pts={pts} unit={unit} />)}
    </div>
  );
}

// ---------------------------------------------------------------------------
// bar_chart tool-view (DESIGN.md "bar_chart tool-view"; binding mock
// docs/mocks/bar-charts/c-tabbed-card.html). Data-only (#1/#9): the model fills
// category labels + named number series; the component assigns each series its
// color key (s0..s5 → the domain accents) and owns the grouped/stacked
// interaction. Same tabbed shell as ChartCard, reusing the .tv-cc-* chrome.

interface BarCategory {
  label: string;
  note?: string;
}
interface BarSeries {
  name: string;
  key: number;
  values: number[];
}

/** ~5-interval ceiling on a 1/2/5 × 10ⁿ step, so the top gridline is a round number. */
function niceMax(v: number): number {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  const n = v / p;
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
  return step * p;
}

function parseBars(data: Record<string, unknown>): { cats: BarCategory[]; series: BarSeries[] } {
  const cats = Array.isArray(data.categories)
    ? (data.categories as Record<string, unknown>[]).map((c) => {
        const o = c ?? {};
        return {
          label: String(o.label ?? ""),
          ...(typeof o.note === "string" ? { note: o.note } : {}),
        };
      })
    : [];
  const series = Array.isArray(data.series)
    ? (data.series as Record<string, unknown>[]).map((s, i) => {
        const o = s ?? {};
        // Color key comes from the payload but is clamped to the palette size — the
        // model never authors a color, only picks a slot (usually the series index).
        const key = Number.isFinite(Number(o.key)) ? ((Number(o.key) % 6) + 6) % 6 : i % 6;
        return {
          name: String(o.name ?? `Series ${i + 1}`),
          key,
          values: Array.isArray(o.values) ? (o.values as unknown[]).map((v) => Number(v) || 0) : [],
        };
      })
    : [];
  return { cats, series };
}

function barTotals(cats: BarCategory[], series: BarSeries[]): number[] {
  return cats.map((_, i) => series.reduce((a, s) => a + (s.values[i] ?? 0), 0));
}

function fmtBar(v: number): string {
  return Number.isInteger(v) ? String(v) : String(Math.round(v * 100) / 100);
}

type BarTab = "chart" | "table" | "stats";

/** The bar canvas: single or multi-series, grouped or stacked, zero-baselined (the
 * axis extends below zero only if a value is negative). Tapping a band selects it. */
function BarPlot({
  cats,
  series,
  stacked,
  sel,
  onSel,
}: {
  cats: BarCategory[];
  series: BarSeries[];
  stacked: boolean;
  sel: number | null;
  onSel: (i: number | null) => void;
}): ReactNode {
  const W = 352;
  const H = 260;
  const L = 30;
  const R = 12;
  const T = 16;
  const B = 34;
  const multi = series.length > 1;
  const useStack = stacked && multi;
  const totals = barTotals(cats, series);
  const flat = series.flatMap((s) => s.values);
  const dataMax = useStack ? Math.max(0, ...totals) : Math.max(0, ...flat);
  const dataMin = Math.min(0, ...flat);
  const ymax = niceMax(dataMax);
  const ymin = dataMin < 0 ? -niceMax(-dataMin) : 0;
  const span = ymax - ymin || 1;
  const py = (v: number) => T + (1 - (v - ymin) / span) * (H - T - B);
  const band = (W - L - R) / Math.max(1, cats.length);
  const ticks = ymin < 0 ? [ymin, 0, ymax] : [0, ymax / 2, ymax];

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="tv-bar-svg" role="img" aria-label="bar chart">
      {ticks.map((v) => (
        <g key={`g${v}`}>
          <line className="tv-bar-grid" x1={L} y1={py(v)} x2={W - R} y2={py(v)} />
          <text className="tv-bar-ytick" x={L - 4} y={py(v) + 3} textAnchor="end">
            {fmtBar(Math.round(v * 100) / 100)}
          </text>
        </g>
      ))}
      <line className="tv-bar-zero" x1={L} y1={py(0)} x2={W - R} y2={py(0)} />
      {cats.map((c, ci) => {
        const cx = L + ci * band;
        const inner = band * 0.64;
        const ix = cx + (band - inner) / 2;
        const dim = sel != null && sel !== ci;
        const rects: ReactNode[] = [];
        if (useStack) {
          let acc = 0;
          for (const s of series) {
            const v = s.values[ci] ?? 0;
            const y0 = py(acc);
            const y1 = py(acc + v);
            acc += v;
            rects.push(
              <rect
                key={s.name}
                className={`tv-bar s${s.key}${dim ? " dim" : ""}`}
                x={ix}
                y={Math.min(y0, y1)}
                width={inner}
                height={Math.abs(y0 - y1)}
                rx={2}
              />,
            );
          }
        } else {
          const gw = inner / series.length;
          for (const [si, s] of series.entries()) {
            const v = s.values[ci] ?? 0;
            const y0 = py(0);
            const y1 = py(v);
            rects.push(
              <rect
                key={s.name}
                className={`tv-bar s${s.key}${dim ? " dim" : ""}`}
                x={ix + si * gw}
                y={Math.min(y0, y1)}
                width={gw * 0.84}
                height={Math.abs(y0 - y1)}
                rx={2}
              />,
            );
          }
        }
        // A value label rides the tallest mark: the stacked total, or (single series)
        // the bar's own value. Grouped multi-series stays unlabeled to avoid clutter.
        const labelTop = useStack
          ? (totals[ci] ?? 0)
          : Math.max(0, ...series.map((s) => s.values[ci] ?? 0));
        return (
          <g
            key={`${c.label}-${ci}`}
            className="tv-bar-cat"
            onPointerDown={() => onSel(sel === ci ? null : ci)}
          >
            {/* full-height hit target so a tap anywhere in the band selects it */}
            <rect x={cx} y={T} width={band} height={H - T - B} fill="transparent" />
            {rects}
            {(useStack || !multi) && (
              <text
                className="tv-bar-vlab"
                x={ix + inner / 2}
                y={py(labelTop) - 4}
                textAnchor="middle"
              >
                {fmtBar(useStack ? (totals[ci] ?? 0) : (series[0]?.values[ci] ?? 0))}
              </text>
            )}
            <text className="tv-bar-xlab" x={cx + band / 2} y={H - B + 15} textAnchor="middle">
              {c.label}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

function BarReadout({
  cats,
  series,
  unit,
  sel,
  grand,
}: {
  cats: BarCategory[];
  series: BarSeries[];
  unit: string;
  sel: number | null;
  grand: number;
}): ReactNode {
  if (sel == null) {
    return (
      <div className="tv-cc-readout tv-bar-readout">
        <span className="tv-cc-rv">Tap a bar to read its value and share of the total.</span>
      </div>
    );
  }
  const catTot = series.reduce((a, s) => a + (s.values[sel] ?? 0), 0);
  const share = grand ? Math.round((catTot / grand) * 100) : 0;
  const note = cats[sel]?.note;
  return (
    <div className="tv-cc-readout tv-bar-readout">
      <span className="tv-cc-rd">{cats[sel]?.label}</span>
      <span className="tv-cc-rv">
        {series.length > 1 ? (
          series.map((s) => (
            <span className="tv-bar-chip" key={s.name}>
              <i className={`tv-bar-key s${s.key}`} />
              <b>{fmtBar(s.values[sel] ?? 0)}</b> {s.name}{" "}
            </span>
          ))
        ) : (
          <>
            <b>{fmtBar(series[0]?.values[sel] ?? 0)}</b> {unit}{" "}
          </>
        )}
        · {share}% of total
        {note ? (
          <>
            {" "}
            · <span className="tv-cc-cite">{note}</span>
          </>
        ) : null}
      </span>
    </div>
  );
}

function BarTable({
  cats,
  series,
  totals,
}: {
  cats: BarCategory[];
  series: BarSeries[];
  totals: number[];
}): ReactNode {
  const multi = series.length > 1;
  return (
    <table className="tv-cc-tbl tv-bar-tbl">
      <thead>
        <tr>
          <th>Category</th>
          {series.map((s) => (
            <th key={s.name} className="num">
              {s.name}
            </th>
          ))}
          {multi && <th className="num">Total</th>}
          <th>Source</th>
        </tr>
      </thead>
      <tbody>
        {cats.map((c, i) => (
          <tr key={`${c.label}-${i}`}>
            <td>{c.label}</td>
            {series.map((s) => (
              <td key={s.name} className="num">
                <b>{fmtBar(s.values[i] ?? 0)}</b>
              </td>
            ))}
            {multi && (
              <td className="num">
                <b>{fmtBar(totals[i] ?? 0)}</b>
              </td>
            )}
            <td className="tv-cc-cite">{c.note ?? "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function BarStats({
  cats,
  series,
  unit,
  totals,
  grand,
}: {
  cats: BarCategory[];
  series: BarSeries[];
  unit: string;
  totals: number[];
  grand: number;
}): ReactNode {
  const maxTot = Math.max(...totals);
  const minTot = Math.min(...totals);
  const maxi = totals.indexOf(maxTot);
  const mini = totals.indexOf(minTot);
  const mean = Math.round((grand / Math.max(1, cats.length)) * 10) / 10;
  const u = unit ? ` ${unit}` : "";
  const top =
    series.length > 1
      ? [...series]
          .map((s) => ({ n: s.name, t: s.values.reduce((a, b) => a + b, 0) }))
          .sort((a, b) => b.t - a.t)[0]
      : null;
  const cell = (label: string, value: ReactNode) => (
    <div className="tv-cc-stat" key={label}>
      <div className="tv-cc-stat-v">{value}</div>
      <div className="tv-cc-stat-l">{label}</div>
    </div>
  );
  return (
    <div className="tv-cc-stats tv-bar-stats">
      {cell(
        "Total",
        <>
          {fmtBar(grand)}
          <small>{u}</small>
        </>,
      )}
      {cell(
        "Biggest",
        <>
          {cats[maxi]?.label} <small>{fmtBar(maxTot)}</small>
        </>,
      )}
      {cell(
        "Smallest",
        <>
          {cats[mini]?.label} <small>{fmtBar(minTot)}</small>
        </>,
      )}
      {cell(
        "Mean",
        <>
          {fmtBar(mean)}
          <small>{u}</small>
        </>,
      )}
      {cell("Bars", cats.length)}
      {cell(
        "Peak share",
        <>
          {grand ? Math.round((maxTot / grand) * 100) : 0}
          <small>%</small>
        </>,
      )}
      {top && (
        <div className="tv-cc-stat tv-bar-stat-wide">
          <div className="tv-cc-stat-v">
            {top.n}{" "}
            <small>
              {fmtBar(top.t)}
              {u}
            </small>
          </div>
          <div className="tv-cc-stat-l">Top series</div>
        </div>
      )}
    </div>
  );
}

function BarChartCard({ data }: ViewProps): ReactNode {
  const { cats, series } = useMemo(() => parseBars(data), [data]);
  const unit = typeof data.unit === "string" ? data.unit : "";
  const title = typeof data.title === "string" ? data.title : "Chart";
  const domain = data.domain === "health" ? "health" : "general";
  const multi = series.length > 1;
  const [tab, setTab] = useState<BarTab>("chart");
  // Multi-series defaults to stacked (the totals read at a glance); a single series
  // ignores the flag. `data.stacked === false` is the only thing that opts out.
  const [stacked, setStacked] = useState<boolean>(data.stacked !== false);
  const [sel, setSel] = useState<number | null>(null);

  const totals = barTotals(cats, series);
  const grand = totals.reduce((a, b) => a + b, 0);
  if (cats.length === 0 || series.length === 0) {
    return <div className="tv-cc-empty">No data to plot.</div>;
  }

  return (
    <div className={`tv-cc tv-bar dom-${domain}`}>
      <div className="tv-cc-cap">
        {title.toLowerCase()} · {cats.length} {cats.length === 1 ? "bar" : "bars"}
      </div>
      <div className="tv-cc-head">
        <span className="tv-cc-now">{fmtBar(grand)}</span>
        <span className="tv-cc-unit">{unit ? `${unit} total` : "total"}</span>
      </div>
      {multi && (
        <div className="tv-bar-legend">
          {series.map((s) => (
            <span key={s.name}>
              <i className={`tv-bar-key s${s.key}`} /> {s.name}
            </span>
          ))}
        </div>
      )}
      <div className="seg-row tv-cc-seg" role="tablist" aria-label={`${title} views`}>
        {(["chart", "table", "stats"] as BarTab[]).map((t) => (
          <button
            type="button"
            key={t}
            role="tab"
            aria-selected={tab === t}
            className={`seg${tab === t ? " seg-on" : ""}`}
            onClick={() => setTab(t)}
          >
            {t === "chart" ? "Chart" : t === "table" ? "Table" : "Stats"}
          </button>
        ))}
      </div>
      {tab === "chart" && (
        <div className="tv-bar-body">
          {multi && (
            <div className="tv-bar-mode">
              <PickOne
                label="bar layout"
                repick
                value={stacked ? "stacked" : "grouped"}
                onPick={(k) => {
                  setStacked(k === "stacked");
                  setSel(null);
                }}
                options={[
                  { key: "stacked", label: "Stacked" },
                  { key: "grouped", label: "Grouped" },
                ]}
              />
            </div>
          )}
          <BarPlot cats={cats} series={series} stacked={stacked} sel={sel} onSel={setSel} />
          <BarReadout cats={cats} series={series} unit={unit} sel={sel} grand={grand} />
        </div>
      )}
      {tab === "table" && <BarTable cats={cats} series={series} totals={totals} />}
      {tab === "stats" && (
        <BarStats cats={cats} series={series} unit={unit} totals={totals} grand={grand} />
      )}
    </div>
  );
}

// --- plan_card -------------------------------------------------------------
// jerv's per-conversation plan (docs/archive/JERV_PLANNING_TOOL_PLAN.md). The tool result
// seeds {session_id, body, status}; the card then owns its own live state, polling
// GET /plans/{id} while the plan is in work so the checklist, the status chip, and the
// auto-resume countdown track the server. Every control POSTs a plan endpoint and folds
// the returned PlanOut back in. `status` is a flag ENUM the theme colors — never a
// model-sent color (#1/#9) — and `approved` is the ONE transition the owner alone makes
// (the Approve button), so web content jerv reads can't talk it into self-approving. The
// continuation runs SERVER-SIDE (a background sweep); this card only DISPLAYS the
// countdown and reflects the next step's answer when the normal chat refresh lands it.

// The plan lifecycle as the card DISPLAYS it: the three server statuses plus the two
// derived states (paused for the owner, all steps done). Each maps to a flag class the
// theme colors and a label.
type PlanState = "not_approved" | "approved" | "in_work" | "await_owner" | "complete";
const PLAN_LABELS: Record<PlanState, string> = {
  not_approved: "Awaiting approval",
  approved: "Approved",
  in_work: "Working to plan",
  await_owner: "Waiting for you",
  complete: "Plan complete",
};
const PLAN_STATUSES = new Set(["not_approved", "approved", "in_work"]);
// The smallest remaining time that reads as a real between-steps WAIT. A continuation armed
// due-now (approve / Continue now / a busy retry) sits below this, so its countdown/controls
// never flash — the step is starting, not waiting. Well under the 60s owner window.
const MIN_COUNTDOWN_MS = 3000;
function planStatus(value: unknown): string {
  return typeof value === "string" && PLAN_STATUSES.has(value) ? value : "not_approved";
}

interface PlanStep {
  text: string;
  checked: boolean;
}

// A markdown checklist line (`- [ ] step` / `- [x] step`, any of -/*/+ bullets) and a
// heading (the plan title). The producer emits the plan as this markdown.
const PLAN_STEP_RE = /^\s*[-*+]\s+\[([ xX])\]\s+(.*)$/;
const PLAN_HEADING_RE = /^\s*#{1,6}\s+(.*)$/;

// Split a plan body into its title (the first heading), the checklist steps, and any
// remaining prose. The steps render as the styled checklist; the prose renders through
// <Markdown>, the same safe path as an assistant turn (no model markup, #9).
function parsePlanBody(body: string): { title: string; steps: PlanStep[]; prose: string } {
  const steps: PlanStep[] = [];
  const proseLines: string[] = [];
  let title = "";
  for (const line of body.split("\n")) {
    const step = line.match(PLAN_STEP_RE);
    if (step) {
      steps.push({ text: step[2] ?? "", checked: (step[1] ?? " ").toLowerCase() === "x" });
      continue;
    }
    const heading = title ? null : line.match(PLAN_HEADING_RE);
    if (heading) {
      title = heading[1] ?? "";
      continue;
    }
    proseLines.push(line);
  }
  return { title, steps, prose: proseLines.join("\n").trim() };
}

// A step's elapsed time for the plan card — compact "2m 14s" / "45s" / "1h 3m". The server
// rounds and clamps `secs` to a non-negative int; guard defensively all the same.
function formatDuration(secs: number): string {
  const s = Math.max(0, Math.round(secs));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) {
    const rem = s % 60;
    return rem ? `${m}m ${rem}s` : `${m}m`;
  }
  const h = Math.floor(m / 60);
  const remM = m % 60;
  return remM ? `${h}h ${remM}m` : `${h}h`;
}

// A task needs no more work once done or skipped; an open sub-task keeps its parent open.
function taskClosed(t: PlanTask): boolean {
  return t.status === "done" || t.status === "skipped";
}
function taskOpen(t: PlanTask): boolean {
  return !taskClosed(t) || (t.subtasks ?? []).some((st) => !taskClosed(st));
}

// How long a task took, from the server's own start and finish stamps (or start to now while
// it runs). Null when it never started.
function taskSecs(t: PlanTask, nowMs: number): number | null {
  if (!t.started_at) return null;
  const start = Date.parse(t.started_at);
  const end = t.finished_at ? Date.parse(t.finished_at) : nowMs;
  if (Number.isNaN(start) || Number.isNaN(end)) return null;
  return Math.max(0, (end - start) / 1000);
}

// The clipboard-with-check plan glyph (the mock's header icon). Neutral stroke; the
// theme owns the color.
function PlanIcon(): ReactNode {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M9 4h6a1 1 0 0 1 1 1h2a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h2a1 1 0 0 1 1-1Z" />
      <path d="M9 13l2 2 4-4" />
    </svg>
  );
}

interface PlanLocal {
  body: string;
  /** The structured plan; null on an older Markdown plan, which `body` alone describes. */
  title: string | null;
  tasks: PlanTask[] | null;
  status: string;
  results: PlanResult[];
  dueAt: string | null;
  awaiting: boolean;
  used: number;
  max: number;
  /** The write this state reflects; Approve sends it so a newer rewrite isn't approved blind. */
  updatedAt: string | null;
  background: boolean;
  /** The chain used up a budget (steps, tokens or time) and stopped for the owner. */
  budgetSpent: boolean;
}

function planFromOut(out: PlanOut): PlanLocal {
  return {
    body: out.body,
    title: out.title ?? null,
    tasks: Array.isArray(out.tasks) ? out.tasks : null,
    status: planStatus(out.status),
    results: out.results ?? [],
    dueAt: out.continuation_due_at,
    awaiting: out.awaiting_owner,
    used: out.continuations_used,
    max: out.max_continuations,
    updatedAt: out.updated_at ?? null,
    background: out.background === true,
    budgetSpent: out.budget_spent === true,
  };
}

/** Live state for one conversation's plan (docs/archive/JERV_PLANNING_TOOL_PLAN.md): seeds
 * from the tool-view payload (or a bare status for the omnibox surfaces), then polls
 * GET /plans/{id} while the plan is in work so the checklist, the flag-enum status chip,
 * and the auto-resume countdown track the server-side continuation sweep. Shared by the
 * inline draft card (PlanCard) and the omnibox popover (PlanSheet). Every control POSTs a
 * plan endpoint and folds the returned PlanOut back in; `approved` is the ONE transition
 * the owner alone makes. */
export function usePlanState(
  sessionId: string,
  seed?: {
    planId?: string | undefined;
    body?: string;
    title?: string | null;
    tasks?: PlanTask[] | null;
    status?: string;
    results?: PlanResult[];
    /** The write this seed came from (`updated_at`); a newer one re-reads the plan. */
    stamp?: string | undefined;
  },
  onPlanChanged?: () => void,
) {
  const [plan, setPlan] = useState<PlanLocal>(() => ({
    body: seed?.body ?? "",
    title: seed?.title ?? null,
    tasks: seed?.tasks ?? null,
    status: planStatus(seed?.status),
    results: seed?.results ?? [],
    dueAt: null,
    awaiting: false,
    used: 0,
    max: 0,
    updatedAt: seed?.stamp ?? null,
    background: false,
    budgetSpent: false,
  }));
  // Which plan this hook drives. Two modes, fixed by whether the seed carried a plan id:
  //   • BOUND (inline card): a fixed `seed.planId` — always poll/mutate THAT plan, so an old
  //     card keeps its own state after a newer plan supersedes it.
  //   • RESOLVE (omnibox pill/popover): no seed id — poll GET .../active each time so it FOLLOWS
  //     the conversation's latest plan, tracking that plan's id for the controls.
  // A ref (not state) so a fold and a mutation read the current id synchronously without a
  // re-render race. `seedRef` exposes the latest seed to the [sessionId]-stable reconcile.
  const seedRef = useRef(seed);
  seedRef.current = seed;
  const planIdRef = useRef<string | null>(seed?.planId ?? null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  // An owner Stop parks an in_work plan (status stays in_work, no continuation pending):
  // suppress the poll so it doesn't spin forever on a plan that won't advance until the
  // owner acts again. Cleared by any non-Stop action or once the server re-arms a window.
  const [halted, setHalted] = useState(false);
  // Approve was refused because jerv rewrote the plan after the owner looked (409).
  const [stale, setStale] = useState(false);
  // Pause the poll while the tab is backgrounded; reconcile on return so a window armed
  // while away is caught without hammering in the background.
  const [visible, setVisible] = useState(() => document.visibilityState !== "hidden");

  // Unmount guard + an action-in-flight guard/sequence, so a poll response that raced an
  // in-card action (or landed after unmount) never clobbers newer folded truth.
  const alive = useRef(true);
  const busyRef = useRef(false);
  const actionSeq = useRef(0);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // The omnibox keeps ONE instance across conversation switches; when the session changes,
  // re-seed from the new chat's status so the pill/popover never shows the previous chat's
  // plan until reconcile lands. Skips the initial mount (useState already seeded) so the
  // inline card — which mounts per view with its full body payload — never flashes empty.
  const seededSid = useRef(sessionId);
  useEffect(() => {
    if (seededSid.current === sessionId) return;
    seededSid.current = sessionId;
    // Re-point at the new chat's plan: a bound card carries its own id; the omnibox drops back
    // to RESOLVE mode (null) so its next poll re-discovers the new conversation's active plan.
    planIdRef.current = seed?.planId ?? null;
    setPlan({
      body: seed?.body ?? "",
      title: seed?.title ?? null,
      tasks: seed?.tasks ?? null,
      status: planStatus(seed?.status),
      results: seed?.results ?? [],
      dueAt: null,
      awaiting: false,
      used: 0,
      max: 0,
      updatedAt: seed?.stamp ?? null,
      background: false,
      budgetSpent: false,
    });
    // seed is read fresh on a session switch, not tracked as a dep (it changes identity
    // every render); the switch is keyed off sessionId alone (the guard above early-returns
    // unless it changed, so the seed deps only pacify the linter — they never re-fire it).
  }, [
    sessionId,
    seed?.planId,
    seed?.body,
    seed?.title,
    seed?.tasks,
    seed?.status,
    seed?.results,
    seed?.stamp,
  ]);

  const parsed = parsePlanBody(plan.body);
  // A structured plan counts its top-level tasks and reads its title and prose from the task
  // list; an older Markdown plan reads all three from its body.
  const tasks = plan.tasks;
  const title = tasks ? (plan.title ?? "") : parsed.title;
  const prose = tasks ? "" : parsed.prose;
  const steps: PlanStep[] = tasks
    ? tasks.map((t) => ({ text: t.title, checked: taskClosed(t) }))
    : parsed.steps;
  const doneCount = steps.filter((s) => s.checked).length;
  const allDone = tasks
    ? tasks.length > 0 && !tasks.some(taskOpen)
    : steps.length > 0 && doneCount === steps.length;
  // The display state folds the two derived states over the server status. `not_approved`
  // DOMINATES: a draft is always a draft (its foot is Approve/Edit), even if a stray
  // `awaiting_owner` is set on it — a draft is already waiting for the owner to approve, so
  // the await-owner state must never suppress the Approve control and strand the owner.
  const state: PlanState =
    plan.status === "not_approved"
      ? "not_approved"
      : allDone
        ? "complete"
        : plan.awaiting
          ? "await_owner"
          : (plan.status as PlanState);
  // The plan is "live" (working the checklist) while in_work/approved and neither paused
  // for the owner nor finished — that's when the card polls and can show a countdown.
  const live =
    (plan.status === "in_work" || plan.status === "approved") &&
    !plan.awaiting &&
    !allDone &&
    !plan.budgetSpent;

  // Reconcile the local state with server truth. Guarded three ways: dropped after unmount,
  // dropped while an in-card action is outstanding, and dropped if an action bumped the
  // sequence since this fetch began — so a stale poll can't overwrite a just-folded PlanOut.
  const reconcile = useCallback(async () => {
    if (!sessionId) return;
    const seq = actionSeq.current;
    const bound = seedRef.current?.planId ?? null;
    try {
      // BOUND: this card's own plan. RESOLVE: the session's active plan (may be a newer one).
      const out = bound ? await api.getPlan(bound) : await api.getActivePlan(sessionId);
      if (!alive.current || busyRef.current || actionSeq.current !== seq) return;
      if (out == null) return; // omnibox, no plan for this chat yet — keep the seed
      planIdRef.current = out.plan_id;
      const next = planFromOut(out);
      setPlan(next);
      setNow(Date.now()); // re-anchor so the countdown gate reads a fresh remaining (no flash)
      // A re-armed window / awaiting / a status change means the plan is advancing again —
      // un-park the poll (a Stop that stays parked keeps dueAt null + in_work).
      if (next.dueAt != null || next.awaiting || next.status !== "in_work") setHalted(false);
    } catch {
      // 404 = no such plan / no plan row yet (keep the seed); other blips retry next tick.
    }
  }, [sessionId]);

  // Reconcile on mount AND whenever the seed status changes for the SAME session, REGARDLESS
  // of `live`: the seed (a frozen tool-view payload, or the session-list status for the omnibox
  // pill/popover) can be stale. In particular, approving in the INLINE card refreshes the
  // session list, which flips this hook's seed `not_approved`→`approved` — without this pull
  // the composer pill wouldn't reflect the approval until the owner switched conversations
  // (the reported bug). A since-approved/-completed seed likewise can't strand an "Awaiting
  // approval" card. seed?.status is a deliberate trigger — re-reconcile when the session-list
  // status flips (e.g. an inline-card approve), not just on mount; the effect body reads server
  // truth (getPlan / getActivePlan), not the seed value itself.
  // biome-ignore lint/correctness/useExhaustiveDependencies: intentional seed?.status trigger
  useEffect(() => {
    void reconcile();
  }, [reconcile, seed?.status]);

  // A newer write of this plan in the same turn (one card stands for all of them) re-reads it,
  // unless the owner has the editor open, so a half-typed edit is never thrown away.
  const stamp = seed?.stamp;
  const editingRef = useRef(editing);
  editingRef.current = editing;
  const firstStamp = useRef(stamp);
  useEffect(() => {
    if (stamp === firstStamp.current || editingRef.current) return;
    void reconcile();
  }, [stamp, reconcile]);

  // Track tab visibility; on regaining focus, reconcile once (catches a window the server
  // armed while the tab was hidden, including after a Stop the owner later resumed).
  useEffect(() => {
    const onVis = () => {
      const v = document.visibilityState !== "hidden";
      setVisible(v);
      if (v) void reconcile();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, [reconcile]);

  // Poll while the plan is live (and not parked by a Stop, and the tab is visible) so the
  // checklist, the countdown, and awaiting_owner follow the server sweep. "in_work with no
  // countdown" is a NORMAL transient (a continuation turn running, or the gap before the
  // next window arms), so we deliberately don't cease merely on "no countdown" — only an
  // owner Stop (`halted`) or a hidden tab pauses it.
  useEffect(() => {
    if (!sessionId || !live || halted || !visible) return;
    const id = setInterval(() => void reconcile(), 5000);
    return () => clearInterval(id);
  }, [sessionId, live, halted, visible, reconcile]);

  // A 1s ticker while a countdown shows, anchored to the SERVER's due timestamp so
  // reopening mid-window shows the true remaining time (like TaskStatus's elapsed timer).
  // Keyed off `!editing` too, so it doesn't run hidden behind the editor.
  const dueMs = plan.dueAt ? Date.parse(plan.dueAt) : Number.NaN;
  const remainingMs = Number.isNaN(dueMs) ? Number.NaN : Math.max(0, dueMs - now);
  // Only a MEANINGFUL wait shows the countdown. Approve / Continue now / a busy-retry all arm
  // the continuation due-NOW, so their remaining is ~0 — the step is about to run, not waiting,
  // and the "continuing in 0:00" controls must not flash. `now` is re-anchored on every plan
  // fold (below) so this reads a fresh remaining the moment a due-time lands (no one-frame flash).
  const showCountdown = live && !Number.isNaN(remainingMs) && remainingMs >= MIN_COUNTDOWN_MS;
  const countdownVisible = showCountdown && !editing;
  useEffect(() => {
    if (!countdownVisible) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [countdownVisible]);
  const countdown = `${Math.floor(remainingMs / 60000)}:${String(
    Math.floor((remainingMs % 60000) / 1000),
  ).padStart(2, "0")}`;

  const draftState = state === "not_approved";
  // The active step: the first unchecked one while working — a dashed spinner box.
  const activeIdx = live ? steps.findIndex((s) => !s.checked) : -1;

  // Run an in-card action, fold its returned PlanOut, and notify the surface. `halt` parks
  // the poll (Stop); any other action un-parks it. The sequence bump + busy flag make an
  // in-flight poll drop its stale result rather than clobber this fold.
  async function run(fn: () => Promise<PlanOut>, opts?: { halt?: boolean }): Promise<void> {
    if (busyRef.current) return;
    actionSeq.current += 1;
    busyRef.current = true;
    setBusy(true);
    try {
      const out = await fn();
      if (!alive.current) return;
      setPlan(planFromOut(out));
      setNow(Date.now()); // re-anchor so an approve/continue armed due-now reads ~0 (no flash)
      setHalted(opts?.halt === true);
      setStale(false);
      onPlanChanged?.();
    } catch (e) {
      // Leave the card for a retry, and re-read it: a 409 on Approve means jerv rewrote the
      // plan since the owner looked, so show them the newer version and say why.
      if (e instanceof ApiError && e.status === 409) setStale(true);
      void reconcile();
    } finally {
      busyRef.current = false;
      if (alive.current) setBusy(false);
    }
  }

  function startEdit(): void {
    setDraft(plan.body);
    setEditing(true);
  }
  // Correct-in-place then sign off: POST edit, then the owner-only POST approve.
  async function saveApprove(): Promise<void> {
    if (busyRef.current) return;
    const id = planIdRef.current;
    if (!id) return;
    actionSeq.current += 1;
    busyRef.current = true;
    setBusy(true);
    try {
      const edited = await api.editPlan(id, draft);
      const out = await api.approvePlan(id, { seenUpdatedAt: edited.updated_at });
      if (!alive.current) return;
      setPlan(planFromOut(out));
      setNow(Date.now()); // re-anchor so the approve-armed due-now start reads ~0 (no flash)
      setHalted(false);
      setEditing(false);
      onPlanChanged?.();
    } catch {
      // keep the editor open for a retry
    } finally {
      busyRef.current = false;
      if (alive.current) setBusy(false);
    }
  }

  return {
    sessionId,
    plan,
    stale,
    state,
    title,
    prose,
    steps,
    tasks,
    results: plan.results,
    doneCount,
    allDone,
    draftState,
    activeIdx,
    editing,
    draft,
    setDraft,
    busy,
    countdownVisible,
    countdown,
    approve: () => {
      const id = planIdRef.current;
      if (id) void run(() => api.approvePlan(id, { seenUpdatedAt: plan.updatedAt }));
    },
    approveBackground: () => {
      const id = planIdRef.current;
      if (id)
        void run(() => api.approvePlan(id, { background: true, seenUpdatedAt: plan.updatedAt }));
    },
    startEdit,
    cancelEdit: () => setEditing(false),
    saveApprove: () => void saveApprove(),
    continueNow: () => {
      const id = planIdRef.current;
      if (id) void run(() => api.continuePlan(id));
    },
    stop: () => {
      const id = planIdRef.current;
      if (id) void run(() => api.stopPlan(id), { halt: true });
    },
  };
}

export type PlanStateHook = ReturnType<typeof usePlanState>;

// How many progress lines a running task shows without a tap: enough to read what it is
// doing now, few enough that the plan stays a list.
const LIVE_PROGRESS = 3;

// One task row of a structured plan, the Overview look: its status box, title, one-line
// result and time, its sub-tasks beneath, and its notes folded in place behind a tap. A
// running task shows its latest progress lines under the title; the rest of its progress,
// and a finished task's, fold behind the same tap as its notes.
function PlanTaskRow({
  task,
  notes,
  nowMs,
  sub,
}: {
  task: PlanTask;
  notes: PlanResult[];
  nowMs: number;
  sub?: boolean;
}): ReactNode {
  const [open, setOpen] = useState(false);
  const secs = taskSecs(task, nowMs);
  const progress = task.progress ?? [];
  const live = task.status === "active" ? progress.slice(-LIVE_PROGRESS) : [];
  const folded = progress.slice(0, progress.length - live.length);
  const foldable = notes.length > 0 || folded.length > 0;
  const head = (
    <>
      <span className="plan-box" aria-hidden="true">
        {task.status === "done" && (
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M5 12l4 4L19 7" />
          </svg>
        )}
        {task.status === "blocked" && "!"}
        {task.status === "skipped" && "–"}
      </span>
      <span className="plan-task-main">
        <span className="plan-tx">
          <Markdown text={task.title} />
        </span>
        {task.result && <span className="plan-task-res">{task.result}</span>}
        {live.length > 0 && <ProgressLines lines={live} />}
      </span>
      {secs != null && <span className="plan-result-time">{formatDuration(secs)}</span>}
      {foldable && (
        <svg
          className={`plan-results-chevron${open ? " open" : ""}`}
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M9 6l6 6-6 6" />
        </svg>
      )}
    </>
  );
  const cls = `plan-step plan-task ${task.status === "skipped" ? "done skipped" : task.status}${sub ? " sub" : ""}`;
  return (
    <li className={cls}>
      {foldable ? (
        <button
          type="button"
          className="plan-task-head"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          {head}
        </button>
      ) : (
        <div className="plan-task-head">{head}</div>
      )}
      {open && folded.length > 0 && (
        <div className="plan-task-note">
          <ProgressLines lines={folded} />
        </div>
      )}
      {open &&
        notes.map((n, i) => (
          // Notes are append-only and index-ordered; the position is the stable key.
          // biome-ignore lint/suspicious/noArrayIndexKey: append-only ordered notes
          <div key={i} className="plan-result-body plan-task-note">
            <Markdown text={n.note} />
          </div>
        ))}
    </li>
  );
}

function ProgressLines({ lines }: { lines: PlanProgress[] }): ReactNode {
  return (
    <ul className="plan-task-progress">
      {lines.map((p, i) => (
        // Progress is append-only and position-ordered; the index is the stable key.
        // biome-ignore lint/suspicious/noArrayIndexKey: append-only ordered progress
        <li key={i}>{p.text}</li>
      ))}
    </ul>
  );
}

/** A structured plan's tasks, each with its sub-tasks and its own notes. */
function PlanTasks({ tasks, results }: { tasks: PlanTask[]; results: PlanResult[] }): ReactNode {
  // Re-read the clock each 15 s while a task runs, so its time keeps moving.
  const [nowMs, setNowMs] = useState(() => Date.now());
  const running = tasks.some(
    (t) => t.status === "active" || (t.subtasks ?? []).some((st) => st.status === "active"),
  );
  useEffect(() => {
    if (!running) return;
    const id = setInterval(() => setNowMs(Date.now()), 15000);
    return () => clearInterval(id);
  }, [running]);
  const notesFor = (id: string) => results.filter((r) => r.task_id === id);
  return (
    <ul className="plan-steps plan-tasks">
      {tasks.map((t) => (
        <Fragment key={t.id}>
          <PlanTaskRow task={t} notes={notesFor(t.id)} nowMs={nowMs} />
          {(t.subtasks ?? []).map((st) => (
            <PlanTaskRow key={st.id} task={st} notes={notesFor(st.id)} nowMs={nowMs} sub />
          ))}
        </Fragment>
      ))}
    </ul>
  );
}

/** The plan body — head + flag-enum status chip, prose, the live checklist (or the
 * editor), the auto-resume countdown, the await-owner notice, and the owner foot.
 * Rendered inline while the plan is a draft (PlanCard) and inside the omnibox popover once
 * it's working (PlanSheet). */
export function PlanBody({ st }: { st: PlanStateHook }): ReactNode {
  const {
    state,
    title,
    prose,
    steps,
    tasks,
    results: allResults,
    doneCount,
    allDone,
    draftState,
    activeIdx,
    editing,
    draft,
    setDraft,
    busy,
    countdownVisible,
    countdown,
    plan,
    stale,
    approve,
    approveBackground,
    startEdit,
    cancelEdit,
    saveApprove,
    continueNow,
    stop,
  } = st;
  // The step-results scratchpad: one collapsible per finished step (each entry folds on its
  // own), defaulting to CLOSED (inline card and omnibox modal alike), so a long run's results
  // don't dominate the card until the owner opens the step they care about.
  const [openResults, setOpenResults] = useState<ReadonlySet<number>>(() => new Set<number>());
  // A structured plan's task notes fold under their task; only notes about the whole plan
  // stay in the results list below.
  const results = tasks ? allResults.filter((r) => !r.task_id) : allResults;
  const toggleResult = useCallback((i: number) => {
    setOpenResults((prev) => {
      const next = new Set(prev);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });
  }, []);
  return (
    <div className={`plan-card flag-${state}`}>
      <div className="plan-head">
        <span className="plan-kb" aria-hidden="true">
          <PlanIcon />
        </span>
        <span className="plan-title">{title || "Plan"}</span>
        {/* <output> is an implicit polite live region: the state label is announced on
            change (draft→approved→working→awaiting→complete). */}
        <output className={`plan-chip flag-${state}`}>{PLAN_LABELS[state]}</output>
      </div>
      {prose && (
        <div className="plan-body">
          <Markdown text={prose} />
        </div>
      )}
      {editing ? (
        <textarea
          className="plan-edit"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          aria-label="Correct the plan"
        />
      ) : tasks ? (
        <PlanTasks tasks={tasks} results={allResults} />
      ) : (
        steps.length > 0 && (
          <ul className="plan-steps">
            {steps.map((s, i) => (
              <li
                // Steps come from the parsed body in stable order; the index keys them.
                // biome-ignore lint/suspicious/noArrayIndexKey: positional checklist steps
                key={i}
                className={`plan-step${s.checked ? " done" : ""}${i === activeIdx ? " active" : ""}`}
              >
                <span className="plan-box" aria-hidden="true">
                  {s.checked && (
                    <svg
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.4"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                    >
                      <path d="M5 12l4 4L19 7" />
                    </svg>
                  )}
                </span>
                {/* Inline Markdown so a step's `**bold**` renders instead of showing literal
                    asterisks; the CSS collapses its block wrapper to inline. */}
                <span className="plan-tx">
                  <Markdown text={s.text} />
                </span>
              </li>
            ))}
          </ul>
        )
      )}

      {/* The step-results scratchpad (append-only): each finished step's synthesis, so the
          findings live in one visible place — not buried in a turn's collapsed tool trace —
          and the final step reads them all to write the deliverable. One collapsible per
          step (each folds independently), default CLOSED (card and modal alike). Hidden
          entirely while editing. */}
      {!editing && results.length > 0 && (
        <div className="plan-results">
          <ol className="plan-results-list">
            {results.map((r, i) => {
              const open = openResults.has(i);
              return (
                <li
                  // Append-only, index-ordered; the position is the stable key.
                  // biome-ignore lint/suspicious/noArrayIndexKey: append-only ordered results
                  key={i}
                  className="plan-result"
                >
                  <button
                    type="button"
                    className={`plan-results-head${open ? " open" : ""}`}
                    aria-expanded={open}
                    onClick={() => toggleResult(i)}
                  >
                    <svg
                      className="plan-results-chevron"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                    >
                      <path d="M9 6l6 6-6 6" />
                    </svg>
                    <span className="plan-result-label">{r.heading || `Step ${i + 1}`}</span>
                    {typeof r.secs === "number" && (
                      <span className="plan-result-time">{formatDuration(r.secs)}</span>
                    )}
                  </button>
                  {open && r.note && (
                    <div className="plan-result-body">
                      <Markdown text={r.note} />
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
        </div>
      )}

      {/* The auto-resume countdown: the card DISPLAYS the server's window and offers the
          two owner overrides — Continue now (arm it due-now) and Stop (cancel it). The
          text body is a live region (an implicit-status <output>) so the ticking + the
          "continuing now" flip are announced; the buttons stay outside it. */}
      {countdownVisible && (
        <div className="plan-resume">
          <span className="plan-resume-lead" aria-hidden="true">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.7"
              aria-hidden="true"
            >
              <circle cx="12" cy="12" r="9" />
              <path d="M12 8v4l3 2" />
            </svg>
          </span>
          <output className="plan-resume-body">
            <span className="plan-resume-txt">
              continuing in <b className="plan-count">{countdown}</b>
            </span>
            {plan.max > 0 && (
              <span className="plan-resume-sub">
                auto-step {plan.used + 1} of {plan.max}
              </span>
            )}
          </output>
          <span className="plan-resume-acts">
            <button
              type="button"
              className="plan-mini primary"
              disabled={busy}
              onClick={continueNow}
            >
              Continue now
            </button>
            <button type="button" className="plan-mini" disabled={busy} onClick={stop}>
              Stop
            </button>
          </span>
        </div>
      )}

      {/* Paused for the owner: the distinct violet state, no countdown — jerv set
          await_owner and won't auto-continue until the owner replies. */}
      {state === "await_owner" && !editing && (
        <div className="plan-await">
          <span className="plan-await-lead" aria-hidden="true">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.7"
              aria-hidden="true"
            >
              <path d="M18 11V6a2 2 0 0 0-4 0M14 10V4a2 2 0 0 0-4 0v6M10 10.5V6a2 2 0 0 0-4 0v8a7 7 0 0 0 7 7h1a6 6 0 0 0 6-6v-3a2 2 0 0 0-4 0" />
            </svg>
          </span>
          <span className="plan-await-txt">
            Waiting for you — I won't auto-continue until you reply.
          </span>
        </div>
      )}

      {stale && draftState && !editing && (
        <div className="plan-await">
          <span className="plan-await-txt">
            Jerv changed this plan after you opened it. Review it, then approve again.
          </span>
        </div>
      )}

      {plan.budgetSpent && !allDone && !draftState && !editing && (
        <div className="plan-await">
          <span className="plan-await-txt">
            Paused: this plan used its {plan.background ? "background " : ""}budget of steps, tokens
            or time. Send a message to keep going.
          </span>
        </div>
      )}

      {/* The owner-only Approve/Edit foot (draft), the edit-mode Save foot, or the plain
          progress foot while working / complete. */}
      {editing ? (
        <div className="plan-foot">
          <span className="plan-prog">editing…</span>
          <span className="plan-acts">
            <button type="button" className="plan-mini" disabled={busy} onClick={cancelEdit}>
              Cancel
            </button>
            <button
              type="button"
              className="plan-mini primary"
              disabled={busy}
              onClick={saveApprove}
            >
              Save &amp; approve
            </button>
          </span>
        </div>
      ) : draftState ? (
        <div className="plan-foot">
          <span className="plan-prog">
            {doneCount} of {steps.length} {tasks ? "tasks" : "steps"}
          </span>
          <span className="plan-acts">
            <span className="plan-you">you</span>
            <button type="button" className="plan-mini" disabled={busy} onClick={startEdit}>
              Edit
            </button>
            <button
              type="button"
              className="plan-mini"
              disabled={busy}
              onClick={approveBackground}
              title="Approve and let it run on its own: up to 60 steps or 24 hours"
            >
              Run in background
            </button>
            <button type="button" className="plan-approve" disabled={busy} onClick={approve}>
              Approve
            </button>
          </span>
        </div>
      ) : (
        <div className="plan-foot">
          <span className="plan-prog">
            {allDone
              ? "Plan complete"
              : `${doneCount} of ${steps.length} ${tasks ? "tasks" : "steps"} done`}
          </span>
        </div>
      )}
    </div>
  );
}

/** The `plan_card` tool-view: shown inline only while the plan is a draft (the surface
 * drops it once the session's plan is approved — the in-work plan then lives behind the
 * omnibox pill's popover alone). A thin wrapper over the shared plan state + body. */
function PlanCard({ data, onPlanChanged }: ViewProps): ReactNode {
  const st = usePlanState(
    String(data.session_id ?? ""),
    {
      // The card binds to THIS plan's id, so it keeps polling/mutating its own plan even after
      // a later plan supersedes it in the conversation (no crosstalk with the newer plan).
      planId: data.plan_id ? String(data.plan_id) : undefined,
      body: String(data.body ?? ""),
      title: typeof data.title === "string" ? data.title : null,
      tasks: Array.isArray(data.tasks) ? (data.tasks as PlanTask[]) : null,
      status: planStatus(data.status),
      results: Array.isArray(data.results) ? (data.results as PlanResult[]) : [],
      stamp: typeof data.updated_at === "string" ? data.updated_at : undefined,
    },
    onPlanChanged,
  );
  return <PlanBody st={st} />;
}
/** `image_set` — N crops cut from ONE source image (`crop_regions`,
 * docs/plans/AGENT_CANVAS_PLAN.md W4). GUI gate settled: **B — source photo +
 * filmstrip** (binding mock `docs/mocks/image-set-b-filmstrip.html`; A grid and C
 * labeled list retained as the record).
 *
 * B won on one property the other two lack: the source stays visible with each crop's
 * region boxed on it, so "where did this come from?" needs no tap. That matters here
 * specifically because finding regions in an image fails SILENTLY — it misses instances
 * and mis-places boxes without erroring — and a wrong crop is only obvious beside the
 * region it claims to be.
 *
 * Data-only like every registered view: the payload carries ids and fractional boxes,
 * and this component builds every URL (invariant #9). ONE view per tool call, because
 * persistence keeps only the last view per call — N separate cards would collapse to a
 * single one when the owner reopens the chat. */
function ImageSet({ data }: ViewProps): ReactNode {
  const sourceKind = typeof data.source_kind === "string" ? data.source_kind : "";
  const sourceId = typeof data.source_id === "string" ? data.source_id : "";
  const label = typeof data.label === "string" ? data.label : "regions";
  const truncated = data.truncated === true;
  const crops = Array.isArray(data.crops) ? (data.crops as Record<string, unknown>[]) : [];
  const [open, setOpen] = useState<string | null>(null);
  if (!sourceId || crops.length === 0) return null;

  const sourceSrc =
    sourceKind === "attachment" ? chatAttachmentUrl(sourceId) : generatedImageUrl(sourceId);

  return (
    // No `tool-view` class here: ToolView already wraps every registered component in
    // one, and adding a second nested the card inside itself — an extra border and
    // radius around content that already had them. Every other component in this
    // registry leaves the frame to ToolView; this one now does too.
    <div className="tv-imageset">
      <div className="tv-imageset-head">
        <span className="tv-imageset-title">
          {crops.length} {label}
        </span>
        <span className="tv-imageset-sub">tap to enlarge</span>
      </div>
      <div className="tv-imageset-source">
        <img src={sourceSrc} alt={`source for ${label}`} loading="lazy" />
        {crops.map((crop) => {
          const box = Array.isArray(crop.box) ? (crop.box as number[]) : null;
          if (!box || box.length !== 4 || box.some((v) => typeof v !== "number")) return null;
          const [x1, y1, x2, y2] = box as [number, number, number, number];
          // Keyed by the crop's own image id — the region and its thumbnail are the
          // same element, so a positional key would reorder wrongly on a re-render.
          const boxKey = typeof crop.image_id === "string" ? crop.image_id : `${x1},${y1}`;
          return (
            <span
              key={`box-${boxKey}`}
              className="tv-imageset-box"
              style={{
                left: `${x1 * 100}%`,
                top: `${y1 * 100}%`,
                width: `${(x2 - x1) * 100}%`,
                height: `${(y2 - y1) * 100}%`,
              }}
            />
          );
        })}
      </div>
      <div className="tv-imageset-strip">
        {crops.map((crop, index) => {
          const imageId = typeof crop.image_id === "string" ? crop.image_id : "";
          if (!imageId) return null;
          const cropLabel = typeof crop.label === "string" ? crop.label : `crop ${index + 1}`;
          return (
            <button
              type="button"
              key={imageId}
              className="tv-imageset-frame"
              onClick={() => setOpen(imageId)}
            >
              <img src={generatedImageUrl(imageId)} alt={cropLabel} loading="lazy" />
              <span>{cropLabel}</span>
            </button>
          );
        })}
      </div>
      {truncated ? (
        <div className="tv-imageset-foot">Only the first {crops.length} were cut.</div>
      ) : null}
      {open ? (
        <Lightbox src={generatedImageUrl(open)} alt={label} onClose={() => setOpen(null)} />
      ) : null}
    </div>
  );
}

const REGISTRY: Record<string, (props: ViewProps) => ReactNode> = {
  stat_block: StatBlock,
  data_table: DataTable,
  citation_card: CitationCard,
  list_card: ListCard,
  appointment_card: AppointmentCard,
  location_map: LocationMap,
  place_card: PlaceCard,
  generated_image: GeneratedImage,
  // jerv's generate_music track: the launcher's player in a chat frame (musicCard.tsx).
  generated_music: GeneratedMusicCard,
  // jerv's generate_video render: a player card in the music card's mold (videoCard.tsx).
  generated_video: GeneratedVideoCard,
  // The lines one video_assets call recorded, each playable (narrationCard.tsx).
  narration_lines: NarrationCard,
  // jerv's pronunciation tool: ways to say a word, played and picked (pronunciationCard.tsx).
  pronunciation_picker: PronunciationPickerCard,
  pronunciation_saved: PronunciationSavedCard,
  pronunciation_removed: PronunciationRemovedCard,
  // jerv's puppets: the cast, and a new drawing talking with Keep (puppetCard.tsx).
  puppet_cast: PuppetCastCard,
  puppet_draft: PuppetDraftCard,
  transcript: Transcript,
  video_analysis: VideoAnalysisView,
  task_status: TaskStatusView,
  server_metrics: ServerMetrics,
  weather_card: WeatherCard,
  // jerv's navigate: where it's sending the owner; opens Google Maps in the app (navigationCard.tsx).
  navigation_card: NavigationCard,
  hurricane_card: HurricaneCard,
  // Minecraft_Dave's map card: data slots only, tiles built by the card from the on-box
  // route (DESIGN "`minecraft_map` tool-view" — the owner-approved tile carve-out).
  minecraft_map: MinecraftMapCard,
  subagent_synthesis: SubagentSynthesis,
  deep_research_report: DeepResearchReport,
  // jerv's write_document: a Markdown document the owner keeps (documentCard.tsx).
  markdown_document: DocumentCard,
  // edit_linked: the new version of another chat's document, where it was written.
  linked_document_edit: DocumentCard,
  // jerv's save_file: a file kept from the web, playable or downloadable (savedFileCard.tsx).
  saved_file: SavedFileCard,
  // jerv's make_pdf: the PDF's first page, opening the app's own viewer (pdfCard.tsx).
  pdf_document: PdfCard,
  // jerv's log_food: the meal he counted, with the owner's Approve and log (MealCard.tsx).
  meal_card: MealCard,
  // read_sleep's card, when Jerv picks one: night, wake-ups, schedule, trend or compare.
  sleep_card: SleepChatCard,
  deepest_run: DeepestRun,
  chart: ChartCard,
  lab_chart: ChartCard,
  bar_chart: BarChartCard,
  plan_card: PlanCard,
  // Jerv's ask to search past chats: its approval, inline where it asked (PastChats.tsx).
  past_chats_ask: PastChatsAsk,
  // Jerv's ask to read the owner's health statistics, off in this chat (HealthStats.tsx).
  health_stats_ask: HealthStatsAsk,
  location_access_ask: LocationAccessAsk,
  chat_message: ChatMessageCard,
  chat_question: ChatQuestionCard,
  past_chats_results: PastChatsFound,
  image_set: ImageSet,
  code_run: CodeRun,
  browse_trace: BrowseTrace,
  step_images: StepImages,
  diff: DiffView,
  // The Coder agent's question for the owner; its tap sends through CoderAskContext.
  coder_ask: CoderAskCard,
  // jerv's future_task: its booking, its ask for the owner's OK, or its refusal (FutureTasks.tsx).
  future_task: FutureTaskCard,
  // jerv's widget save that waits for the owner: every address, Allow or Don't (WidgetApproval.tsx).
  widget_approval: WidgetApprovalCard,
  widget_card: WidgetCardView,
  // A widget schedule Dave set after outside text: the owner's one tap sets it.
  widget_schedule_ask: WidgetScheduleAskCard,
  // jerv's offer to save a widget to the box's library: the owner's Save writes it.
  widget_library_save: WidgetLibrarySaveCard,
  // A widget watch's receipt: cadence, end, rules, Pause and Stop, or Allow on an ask.
  watch_receipt: WatchReceiptCard,
  // A shared pad change: the pad, its version, View and Undo (SharedPads.tsx).
  shared_pad_receipt: SharedPadReceipt,
};

/** Views that render inside their tool's STEP rather than in the bubble.
 *
 * `code_run` is the working, not the answer: it belongs where the owner goes to check a
 * number (the Worked panel, and G's popover), not stacked under every reply that did some
 * arithmetic. Keeping the membership HERE rather than in the surface means the step and the
 * bubble read the same list, so a view can never render in both or in neither
 * (docs/archive/SHOW_THE_WORKING_PLAN.md D2). `browse_trace` is the same kind of thing: what
 * the browser did on the site, opened from the "Browsed a site" step (binding mock
 * docs/mocks/browse-trace/a-timeline.html). */
export const STEP_VIEWS: ReadonlySet<string> = new Set([
  "code_run",
  "browse_trace",
  "step_images",
  // A Coder edit's diff: the change belongs on the "Edited a file" step that made it.
  "diff",
]);

/** A view the tool kept on the Artifacts shelf without a card in the chat: `save_file` with
 * `show=false` (owner 2026-12-21: a report's dozen source pictures needn't each "spam" the
 * chat). It still rides the turn's views, since the shelf is folded from them; only the
 * bubble skips it, as it skips a plan. */
export function isShelfOnly(v: ViewPayload): boolean {
  return v.data.shelf_only === true;
}

export function isKnownView(name: string): boolean {
  return name in REGISTRY;
}

/** Render a tool-result view from its payload, or nothing if the named component
 * is not registered (an unknown `view` is rejected, never rendered). */
export function ToolView({
  payload,
  onOpenSession,
  onDeferredComplete,
  onPlanChanged,
  readAloud,
}: {
  payload: ViewPayload;
  onOpenSession?: ((sessionId: string) => void) | undefined;
  onDeferredComplete?: ((resumeMessage: string) => void) | undefined;
  onPlanChanged?: (() => void) | undefined;
  readAloud?: ReportReadAloud | undefined;
}): ReactNode {
  const Component = REGISTRY[payload.view];
  const shared = useContext(ShareModeContext);
  if (!Component) return null;
  const withheld = shared ? SHARE_WITHHELD_VIEWS.get(payload.view) : undefined;
  if (withheld) {
    return (
      <div className={`tool-view surface-${payload.surface}`}>
        <p className="tv-withheld">{withheld}</p>
      </div>
    );
  }
  return (
    <div className={`tool-view surface-${payload.surface}`}>
      <Component
        data={payload.data}
        refs={payload.refs}
        onOpenSession={onOpenSession}
        onDeferredComplete={onDeferredComplete}
        onPlanChanged={onPlanChanged}
        readAloud={readAloud}
      />
    </div>
  );
}
