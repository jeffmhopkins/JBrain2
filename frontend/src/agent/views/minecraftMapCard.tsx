// minecraft_map — Minecraft_Dave's map card in a chat (DESIGN "`minecraft_map` tool-view";
// binding mock docs/mocks/minecraft-map/a-full-bleed.html, "Chat card"; plan §P3).
//
// The payload is data slots only: the world slot, the dimension, the center, the zoom, the
// overlay switches and the one thing the card is about. The card builds every tile request
// itself from the on-box tile route (`minecraftTileUrl`, through the shared renderer) and
// reads nothing else from the payload — a URL-shaped field is never looked at, which is the
// carve-out the owner approved: no model-authored URL ever reaches the render.
//
// One finger scrolls the chat (`touch-action: pan-y`), two fingers pinch the card, a tap on
// a marker shows its coordinates, and a tap anywhere else opens the full map on this spot.

import { type ReactNode, type PointerEvent as ReactPointerEvent, useEffect, useMemo } from "react";
import { useCallback, useRef, useState } from "react";
import {
  ApiError,
  type MinecraftDim,
  type MinecraftMapMarkers,
  type MinecraftMapPlayer,
  type MinecraftMapPlayers,
  type MinecraftStructure,
  type MinecraftTimeline,
  type MinecraftTimelineEvent,
  api,
} from "../../api/client";
import {
  AnchorIcon,
  BedIcon,
  CastleIcon,
  CopyIcon,
  CrosshairIcon,
  ExpandIcon,
  MapIcon,
  PinIcon,
  PortalIcon,
  RadarIcon,
  RouteIcon,
  ShieldCheckIcon,
  SkullIcon,
  UserIcon,
} from "../../components/icons";
import {
  type BaseLayer,
  type Frame,
  GLYPHS,
  type MapView,
  type ScanWords,
  clamp,
  clusterMarkers,
  clusterTarget,
  deathCause,
  dimName,
  fmtClock,
  fmtDay,
  hitTest,
  overworldSide,
  pathUpTo,
  playersIn,
  scaleOfZoom,
  scanPlate,
  scanShown,
  scanWords,
  statusLine,
  structureInfo,
  tileKey,
  toScreen,
  toWorld,
  visibleTiles,
  zoomAt,
} from "../../minecraftMap";
import { jobOf } from "../../minecraftMapLayers";
import {
  type Avoid,
  beaconKey,
  beaconWords,
  gateCenter,
  gateWords,
} from "../../minecraftMapMarkers";
import { openMinecraftMap } from "../../minecraftMapNav";
import { ScanLines } from "../../screens/MinecraftScanLines";
import {
  LEGEND,
  type Label,
  type Marker,
  type TileEntry,
  type Tokens,
  asSurvey,
  beaconGlyph,
  bearingLine,
  bedGlyph,
  clusterBadge,
  colorOf,
  drawScale,
  drawTiles,
  drawWorldMarkers,
  fetchTile,
  gateGlyph,
  line,
  markerGlyph,
  markerLabel,
  markerOwn,
  mobTile,
  placeLabels,
  playerDisc,
  readTokens,
  scaleRect,
  scanSquare,
  spotMark,
  stars,
  structGlyph,
  targetMark,
  villagerDisc,
} from "../../screens/minecraftMapDraw";

// ---- the payload: every slot checked, everything else ignored ----

export type McFocusKind =
  | "death"
  | "player"
  | "place"
  | "structure"
  | "spot"
  | "gate"
  | "beacon"
  | "scan"
  | "villager"
  | "pet"
  | "bed";
export type McOverlay = "trails" | "deaths" | "structures" | "players" | "beacons" | "gates";

export interface McFocus {
  kind: McFocusKind;
  label: string;
  x: number;
  y: number | null;
  z: number;
  /** When it happened (epoch s): a death, or where a player was last seen. */
  at: number | null;
  cause: string | null;
  killer: string | null;
  /** A `bed` focus's point as the pack last saw it (§M8): `other` is no bed seen there. */
  spawn?: "bed" | "anchor" | "other" | null | undefined;
}

export interface McMapCard {
  slot: string;
  world: string;
  loaded: boolean;
  dim: MinecraftDim;
  x: number;
  z: number;
  zoom: number;
  overlays: Record<McOverlay, boolean>;
  focus: McFocus | null;
  /** Whose travel log the trail and deaths come from, and over when (null: the last day). */
  trail: { player: string; gamertag: string; from: number | null; to: number | null } | null;
}

const DIM_IDS: MinecraftDim[] = ["overworld", "nether", "the_end"];
const FOCUS_KINDS: McFocusKind[] = [
  "death",
  "player",
  "place",
  "structure",
  "spot",
  "gate",
  "beacon",
  "scan",
  "villager",
  "pet",
  "bed",
];
const SPAWN_KINDS = ["bed", "anchor", "other"] as const;
const OVERLAY_IDS: McOverlay[] = ["trails", "deaths", "structures", "players", "beacons", "gates"];
/** The world's edge: Bedrock's ±30 million blocks. */
const WORLD_MAX = 30_000_000;
const LABEL_MAX = 40;
const SLOT_RE = /^slot[1-9]$/;
/** The tile route's zooms: 4 is one pixel per chunk, -3 eight pixels per block. */
const ZOOM_MIN = -3;
const ZOOM_MAX = 4;
const DAY_S = 86_400;

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const coord = (v: unknown): number | null => {
  const n = num(v);
  return n === null ? null : clamp(Math.round(n), -WORLD_MAX, WORLD_MAX);
};
const str = (v: unknown, max: number): string =>
  typeof v === "string" ? v.replace(/\s+/g, " ").trim().slice(0, max) : "";
const obj = (v: unknown): Record<string, unknown> | null =>
  v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;

/** The card's slots, each checked and clamped; null when there is no world to draw. Only
 *  these fields are read — anything else in the payload, a URL above all, is ignored. */
export function parseMinecraftMap(data: Record<string, unknown>): McMapCard | null {
  const slot = typeof data.slot === "string" && SLOT_RE.test(data.slot) ? data.slot : null;
  if (!slot) return null;
  const dim = DIM_IDS.find((d) => d === data.dim) ?? "overworld";
  const f = obj(data.focus);
  let focus: McFocus | null = null;
  const fx = coord(f?.x);
  const fz = coord(f?.z);
  const kind = FOCUS_KINDS.find((k) => k === f?.kind);
  if (f && kind && fx !== null && fz !== null) {
    const y = num(f.y);
    focus = {
      kind,
      label: str(f.label, LABEL_MAX),
      x: fx,
      y: y === null ? null : Math.round(y),
      z: fz,
      at: num(f.at),
      cause: str(f.cause, 40) || null,
      killer: str(f.killer, 60) || null,
      spawn: SPAWN_KINDS.find((k) => k === f.spawn) ?? null,
    };
  }
  const c = obj(data.center);
  const ov = obj(data.overlays);
  const overlays = Object.fromEntries(
    OVERLAY_IDS.map((k) => [k, ov ? ov[k] === true : k !== "players"]),
  ) as Record<McOverlay, boolean>;
  const t = obj(data.trail);
  const player = str(t?.player, 64);
  const zoom = num(data.zoom);
  return {
    slot,
    world: str(data.world, 60),
    loaded: data.loaded === true,
    dim,
    x: coord(c?.x) ?? focus?.x ?? 0,
    z: coord(c?.z) ?? focus?.z ?? 0,
    zoom: zoom === null ? 1 : clamp(Math.round(zoom), ZOOM_MIN, ZOOM_MAX),
    overlays,
    focus,
    trail:
      t && player
        ? { player, gamertag: str(t.gamertag, 32), from: num(t.from), to: num(t.to) }
        : null,
  };
}

// ---- what the card says about the thing it shows ----

interface Shown {
  icon: ReactNode;
  tone: "" | "death" | "st" | "gate" | "bea";
  /** A gate's or beacon's state, as the full map's panel says it. */
  pill?: "open" | "dormant" | "protecting" | undefined;
  title: string;
  sub: string;
  x: number;
  y: number | null;
  z: number;
  dim: MinecraftDim;
  /** A `scan` card's lines, in the held Tricorder's words (§M25). */
  scan?: ScanWords | null;
}

function focusShown(f: McFocus, dim: MinecraftDim, who: string, now: number): Shown {
  const when = f.at ? `${fmtDay(f.at, now)}, ${fmtClock(f.at)} · ` : "";
  const at = { x: f.x, y: f.y, z: f.z, dim };
  if (f.kind === "death") {
    const title = who ? `${who} ${deathCause(f.cause, f.killer)}` : f.label || "A death";
    return { ...at, icon: <SkullIcon size={18} />, tone: "death", title, sub: when + dimName(dim) };
  }
  if (f.kind === "player") {
    return {
      ...at,
      icon: <UserIcon size={18} />,
      tone: "",
      title: f.label || who || "Last seen",
      sub: `${f.at ? "Last seen " : ""}${when}${dimName(dim)}`,
    };
  }
  if (f.kind === "place") {
    return {
      ...at,
      icon: <PinIcon size={18} />,
      tone: "",
      title: f.label || "Saved place",
      sub: `Saved place · ${dimName(dim)}`,
    };
  }
  if (f.kind === "gate" || f.kind === "beacon") {
    // Not in the box's record (yet): what the payload says, and nothing more.
    const gate = f.kind === "gate";
    return {
      ...at,
      icon: gate ? <PortalIcon size={18} /> : <ShieldCheckIcon size={18} />,
      tone: gate ? "gate" : "bea",
      title: f.label || (gate ? "Wormhole gate" : "No-Spawn Beacon"),
      sub: dimName(dim),
    };
  }
  if (f.kind === "bed") {
    return {
      ...at,
      icon: f.spawn === "anchor" ? <AnchorIcon size={18} /> : <BedIcon size={18} />,
      tone: "",
      title: f.label || "Respawn point",
      sub:
        f.spawn === "other"
          ? `No bed seen there when the pack last looked · ${dimName(dim)}`
          : `Respawn point · ${dimName(dim)}`,
    };
  }
  if (f.kind === "scan") {
    // Until the live route answers: whose scan, and where they were.
    return {
      ...at,
      icon: <RadarIcon size={18} />,
      tone: "",
      title: f.label || who || "Live scan",
      sub: `Tricorder scan · ${dimName(dim)}`,
    };
  }
  if (f.kind === "villager" || f.kind === "pet") {
    // Where the saved world has it (§M4e): it may have moved since the last save.
    const villager = f.kind === "villager";
    const glyph = villager ? jobOf(f.label.split(" ")[0] ?? "").glyph : "paw";
    return {
      ...at,
      icon: (
        <svg
          aria-hidden="true"
          viewBox="0 0 24 24"
          width="18"
          height="18"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d={GLYPHS[glyph]} />
        </svg>
      ),
      tone: "",
      title: f.label || (villager ? "A villager" : "A pet"),
      sub: `${villager ? "Villager" : "Pet"} · as of the world's last save · ${dimName(dim)}`,
    };
  }
  if (f.kind === "structure") {
    return {
      ...at,
      icon: <CastleIcon size={18} />,
      tone: "st",
      title: f.label || "Structure",
      sub: `Located by the server · ${dimName(dim)}`,
    };
  }
  return {
    ...at,
    icon: <CrosshairIcon size={18} />,
    tone: "",
    title: f.label || "This spot",
    sub: dimName(dim),
  };
}

/** The live player a `scan` card is about: its label is their gamertag. */
export function scanner(
  players: MinecraftMapPlayers | null,
  focus: McFocus | null,
): MinecraftMapPlayer | undefined {
  if (focus?.kind !== "scan" || !players) return undefined;
  const who = focus.label.toLowerCase();
  return players.players.find((p) => p.gamertag.toLowerCase() === who);
}

/** A `scan` card's "what it shows": the scanner where they are now, and their scan. */
function scannerShown(p: MinecraftMapPlayer, now: number): Shown {
  return {
    icon: <RadarIcon size={18} />,
    tone: "",
    title: p.gamertag,
    sub: `${p.online ? "Online" : "Offline"} · ${dimName(p.dim)}`,
    x: Math.floor(p.x),
    y: Math.floor(p.y),
    z: Math.floor(p.z),
    dim: p.dim,
    scan: scanWords(p, now),
  };
}

/** A gate or beacon as the card's "what it shows" says it (the full map's panel, shorter). */
function gateShown(g: MinecraftMapMarkers["gates"][number]): Shown {
  const [cx, cz] = gateCenter(g);
  const to = g.target;
  return {
    icon: <PortalIcon size={18} />,
    tone: "gate",
    pill: g.state === "open" ? "open" : "dormant",
    title: gateWords(g).title,
    sub: `${g.planter ? `${g.planter}'s` : "planter unknown"}${
      to ? `, to ${to.place}${to.dim !== g.dim ? ` · ${dimName(to.dim)}` : ""}` : ""
    }`,
    x: Math.floor(cx),
    y: g.y,
    z: Math.floor(cz),
    dim: g.dim,
  };
}

function beaconShown(
  b: MinecraftMapMarkers["beacons"][number],
  all: MinecraftMapMarkers["beacons"],
): Shown {
  const w = beaconWords(b, all);
  return {
    icon: <ShieldCheckIcon size={18} />,
    tone: "bea",
    pill: "protecting",
    title: w.title,
    sub: `${w.sub} · 48 × 48 blocks${w.overlaps}`,
    x: b.x,
    y: b.y,
    z: b.z,
    dim: b.dim,
  };
}

function markerShown(
  m: Marker,
  dim: MinecraftDim,
  now: number,
  marks: MinecraftMapMarkers | null,
): Shown | null {
  if (m.type === "gate") return gateShown(m.g);
  if (m.type === "beacon") return beaconShown(m.b, marks?.beacons ?? []);
  if (m.type === "struct") {
    const s = structureInfo(m.s.structure);
    return {
      icon: (
        <svg
          aria-hidden="true"
          viewBox="0 0 24 24"
          width="18"
          height="18"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d={GLYPHS[s.glyph]} />
        </svg>
      ),
      tone: "st",
      title: s.label,
      sub: `Located by the server · ${dimName(dim)}`,
      x: m.s.x,
      y: null,
      z: m.s.z,
      dim,
    };
  }
  if (m.type === "event" && m.e.kind === "death") {
    const e = m.e;
    return {
      icon: <SkullIcon size={18} />,
      tone: "death",
      title: `${e.gamertag} ${deathCause(e.cause, e.killer)}`,
      sub: `${fmtDay(e.at, now)}, ${fmtClock(e.at)} · ${dimName(dim)}`,
      x: Math.round(e.x ?? 0),
      y: e.y === null ? null : Math.round(e.y),
      z: Math.round(e.z ?? 0),
      dim,
    };
  }
  return null;
}

/** The gate or beacon a `gate` / `beacon` focus names: the payload says only where, so the
 *  card finds it in the box's own record — the gate whose ring is within a couple of blocks
 *  of that spot, the beacon on that block. */
export function focusedMarker(
  marks: MinecraftMapMarkers | null,
  dim: MinecraftDim,
  focus: McFocus | null,
): {
  gate?: MinecraftMapMarkers["gates"][number];
  beacon?: MinecraftMapMarkers["beacons"][number];
} {
  if (!marks || !focus) return {};
  if (focus.kind === "gate") {
    const gate = marks.gates.find((g) => {
      if (g.dim !== dim) return false;
      const [cx, cz] = gateCenter(g);
      return Math.abs(cx - focus.x) <= 3 && Math.abs(cz - focus.z) <= 3;
    });
    return gate ? { gate } : {};
  }
  if (focus.kind === "beacon") {
    const beacon = marks.beacons.find(
      (b) => b.dim === dim && Math.abs(b.x - focus.x) <= 1 && Math.abs(b.z - focus.z) <= 1,
    );
    return beacon ? { beacon } : {};
  }
  return {};
}

// ---- the card ----

type Hit =
  | { kind: "focus"; sx: number; sy: number }
  | { kind: "marker"; sx: number; sy: number; m: Marker }
  | { kind: "cluster"; sx: number; sy: number; members: Marker[] };

const CHIPS: { id: McOverlay; label: string }[] = [
  { id: "trails", label: "Trail" },
  { id: "deaths", label: "Deaths" },
  { id: "structures", label: "Structures" },
  { id: "players", label: "Players" },
  { id: "beacons", label: "Beacons" },
  { id: "gates", label: "Gates" },
];

const TILES_IN_FLIGHT = 4;
const MOVE_SLOP_PX = 8;
const COPIED_MS = 2000;
const LOADING = { tone: "spin", head: "Loading the map…", sub: "Asking the box" } as const;

const isUnreachable = (err: unknown) =>
  !(err instanceof ApiError) || err.status >= 502 || err.status === 0;

export function MinecraftMapCard({ data }: { data: Record<string, unknown> }): ReactNode {
  const card = useMemo(() => parseMinecraftMap(data), [data]);
  if (!card) {
    return <div className="tv-mc-empty">This map can&apos;t be shown.</div>;
  }
  return <McCard card={card} />;
}

function McCard({ card }: { card: McMapCard }): ReactNode {
  const { slot, dim, focus, trail } = card;
  const [ov, setOv] = useState(card.overlays);
  const [picked, setPicked] = useState<Shown | null>(null);
  const [players, setPlayers] = useState<MinecraftMapPlayers | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  const [structs, setStructs] = useState<MinecraftStructure[]>([]);
  const [log, setLog] = useState<MinecraftTimeline | null>(null);
  const [marks, setMarks] = useState<MinecraftMapMarkers | null>(null);
  const [tiles, setTiles] = useState({ visible: 0, pending: 0 });
  const [copied, setCopied] = useState<string | null>(null);
  // The card is a picture of a moment: "now" is when it was drawn, for its day words.
  const [now] = useState(() => Date.now() / 1000);

  const mapEl = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const view = useRef<MapView>({ x: card.x + 0.5, z: card.z + 0.5, s: scaleOfZoom(card.zoom) });
  const frame = useRef<Frame>({ w: 1, h: 1, bottom: 0, top: 0 });
  const dirty = useRef(true);
  const hits = useRef<Hit[]>([]);
  const cache = useRef(new Map<string, TileEntry>());
  const inFlight = useRef(0);
  const tk = useRef<Tokens | null>(null);
  const state = useRef({ ov, players, structs, log, marks });
  state.current = { ov, players, structs, log, marks };

  const redraw = useCallback(() => {
    dirty.current = true;
  }, []);
  // biome-ignore lint/correctness/useExhaustiveDependencies: any change to what's drawn redraws.
  useEffect(redraw, [ov, players, structs, log, marks]);

  // ---- data: the box's own routes, never anything the payload named ----

  useEffect(() => {
    let gone = false;
    api
      .minecraftMapPlayers(slot)
      .then((p) => {
        if (!gone) setPlayers(p);
      })
      .catch((err) => {
        if (!gone && isUnreachable(err)) setUnreachable(true);
      });
    return () => {
      gone = true;
    };
  }, [slot]);

  useEffect(() => {
    if (!ov.structures) return;
    let gone = false;
    api
      .minecraftMapStructures(slot, dim)
      .then((s) => {
        if (!gone) setStructs(s.dimension === dim ? s.structures : []);
      })
      .catch(() => {
        if (!gone) setStructs([]);
      });
    return () => {
      gone = true;
    };
  }, [slot, dim, ov.structures]);

  // The world's beacons and gates (§M26), from the box's own record, never the payload's.
  const aboutMarker = focus?.kind === "gate" || focus?.kind === "beacon";
  const wantMarks = ov.beacons || ov.gates || aboutMarker;
  useEffect(() => {
    if (!wantMarks) return;
    let gone = false;
    api
      .minecraftMapMarkers(slot)
      .then((m) => {
        if (!gone) setMarks(m);
      })
      .catch(() => {
        if (!gone) setMarks(null);
      });
    return () => {
      gone = true;
    };
  }, [slot, wantMarks]);

  const wantLog = !!trail && (ov.trails || ov.deaths);
  useEffect(() => {
    if (!wantLog || !trail) return;
    let gone = false;
    const to = trail.to ?? now;
    const from = trail.from ?? to - DAY_S;
    api
      .minecraftTimeline(slot, Math.min(from, to), to, {
        include: ["trails", "events"],
        players: [trail.player],
      })
      .then((got) => {
        if (!gone) setLog(got);
      })
      .catch(() => {
        if (!gone) setLog(null);
      });
    return () => {
      gone = true;
    };
  }, [slot, trail, wantLog, now]);

  // ---- canvas ----

  useEffect(() => {
    const el = mapEl.current;
    if (!el) return;
    const fit = () => {
      const r = el.getBoundingClientRect();
      frame.current = { w: Math.max(1, r.width), h: Math.max(1, r.height), bottom: 0, top: 0 };
      const c = canvas.current;
      if (c) {
        const d = window.devicePixelRatio || 1;
        c.width = Math.max(1, Math.round(r.width * d));
        c.height = Math.max(1, Math.round(r.height * d));
      }
      redraw();
    };
    fit();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [redraw]);

  useEffect(() => {
    const mo =
      typeof MutationObserver === "undefined"
        ? null
        : new MutationObserver(() => {
            tk.current = null;
            redraw();
          });
    // Themes past Dark+ / Light change only inline colors, under the same data-theme.
    mo?.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme", "style"],
    });
    return () => mo?.disconnect();
  }, [redraw]);

  const want = useCallback(
    (
      key: string,
      t: { zoom: number; tx: number; tz: number },
      layer: BaseLayer,
    ): TileEntry | null => {
      const have = cache.current.get(key);
      const retry = have?.state === "failed" && Date.now() - have.at > 15_000;
      if (have && !retry) return have;
      if (inFlight.current >= TILES_IN_FLIGHT) return have ?? null;
      const entry: TileEntry = { img: null, at: Date.now(), state: "loading" };
      cache.current.set(key, entry);
      inFlight.current++;
      fetchTile(slot, dim, t.zoom, t.tx, t.tz, layer)
        .then((img) => cache.current.set(key, { img, at: Date.now(), state: "ok" }))
        .catch(() => cache.current.set(key, { img: null, at: Date.now(), state: "failed" }))
        .finally(() => {
          inFlight.current--;
          redraw();
        });
      return entry;
    },
    [slot, dim, redraw],
  );

  const draw = useCallback(() => {
    const c = canvas.current;
    const ctx = c?.getContext?.("2d");
    const el = mapEl.current;
    if (!c || !ctx || !el) return;
    const st = state.current;
    if (!tk.current) tk.current = readTokens(el);
    const t = tk.current;
    const f = frame.current;
    const v = view.current;
    const d = c.width / Math.max(1, f.w);
    ctx.setTransform(d, 0, 0, d, 0, 0);
    ctx.fillStyle = t.voidc;
    ctx.fillRect(0, 0, f.w, f.h);
    if (dim === "the_end") stars(ctx, f, t);

    ctx.imageSmoothingEnabled = false;
    const spots = visibleTiles(v, f);
    const pending = drawTiles(
      ctx,
      spots,
      "surface",
      (s, layer) => cache.current.get(tileKey(slot, dim, s, layer)),
      (s, layer) => want(tileKey(slot, dim, s, layer), s, layer),
      t,
    );
    setTiles((p) =>
      p.visible === spots.length && p.pending === pending ? p : { visible: spots.length, pending },
    );

    const labels: Label[] = [];
    const next: Hit[] = [];
    const off = (sx: number, sy: number) => sx < -30 || sy < -30 || sx > f.w + 30 || sy > f.h + 30;
    const steel = colorOf(t, "--steel");

    if (st.ov.trails && st.log?.trails) {
      for (const tr of st.log.trails) {
        for (const seg of tr.segments) {
          if (seg.dim !== dim) continue;
          line(ctx, v, f, pathUpTo(seg, Number.POSITIVE_INFINITY), steel, t, "full");
        }
      }
    }

    const markers: Marker[] = [];
    // Beacons and gates under every tile, in the full map's order; the card's own gate or
    // beacon is the tapped one, drawn with its line, pin and label (§M26).
    const mine = focusedMarker(st.marks, dim, focus);
    const world = drawWorldMarkers(ctx, v, f, t, {
      beacons: st.marks?.beacons ?? [],
      gates: st.marks?.gates ?? [],
      dim,
      showBeacons: st.ov.beacons || !!mine.beacon,
      showGates: st.ov.gates || !!mine.gate,
      selBeacon: mine.beacon ? beaconKey(mine.beacon) : null,
      selGate: mine.gate ? mine.gate.id : null,
    });
    const avoid: Avoid = { rects: [...world.avoid.rects], segs: [...world.avoid.segs] };
    // A `scan` card's scanner (§M25): their square, the block it found and the bearing to it,
    // over the areas and under the tiles, as on the full map.
    const who = scanner(st.players, focus);
    if (who?.scan && scanShown(who) && who.dim === dim) {
      const fd = who.scan.state === "found" ? who.scan.found : null;
      scanSquare(ctx, v, f, who, steel, !!fd, t);
      if (fd && fd.dim === dim) {
        const [sx, sy] = toScreen(v, f, fd.x + 0.5, fd.z + 0.5);
        bearingLine(ctx, v, f, [who.x, who.z], [fd.x + 0.5, fd.z + 0.5], steel, t);
        const [px, py] = toScreen(v, f, who.x, who.z);
        // The plate keeps off its own bearing and block too, so neither is ever hidden.
        avoid.segs.push({ ax: px, ay: py, bx: sx, by: sy, own: `scan:${who.xuid}` });
        targetMark(ctx, sx, sy, steel, t);
        avoid.rects.push({ x: sx - 12, y: sy - 12, w: 24, h: 24, own: `scan:${who.xuid}` });
      }
    }
    for (const m of world.markers) if (!off(m.sx, m.sy)) markers.push(m);
    for (const p of world.pins) {
      const [x, z] = gateCenter(p.g);
      next.push({
        kind: "marker",
        sx: p.sx,
        sy: p.sy,
        m: { type: "gate", g: p.g, x, z, sx: p.sx, sy: p.sy, pr: 2 },
      });
    }
    labels.push(...world.labels);
    if (st.ov.structures) {
      for (const s of st.structs) {
        const [sx, sy] = toScreen(v, f, s.x + 0.5, s.z + 0.5);
        if (!off(sx, sy)) markers.push({ type: "struct", s, x: s.x, z: s.z, sx, sy, pr: 5 });
      }
    }
    const isFocus = (e: MinecraftTimelineEvent) =>
      focus?.kind === "death" && focus.at !== null && Math.abs(e.at - focus.at) < 2;
    if (st.ov.deaths && st.log?.events) {
      for (const e of st.log.events) {
        if (e.kind !== "death" || e.dim !== dim || e.x === null || e.z === null) continue;
        if (isFocus(e)) continue; // the focus draws itself, on top
        const [sx, sy] = toScreen(v, f, e.x + 0.5, e.z + 0.5);
        if (!off(sx, sy)) markers.push({ type: "event", e, x: e.x, z: e.z, sx, sy, pr: 1 });
      }
    }
    for (const cl of clusterMarkers(markers)) {
      const one = cl.members[0];
      if (cl.members.length === 1 && one) {
        markerGlyph(ctx, one, t, false);
        const txt = markerLabel(one);
        if (txt && v.s >= 0.25) labels.push({ txt, x: one.sx, y: one.sy - 8, pr: one.pr });
        const own = markerOwn(one);
        if (own) avoid.rects.push({ x: one.sx - 12, y: one.sy - 12, w: 24, h: 24, own });
        next.push({ kind: "marker", sx: one.sx, sy: one.sy, m: one });
      } else {
        clusterBadge(ctx, cl, t);
        next.push({ kind: "cluster", sx: cl.sx, sy: cl.sy, members: cl.members });
      }
    }

    // The card's gate or beacon, ringed — under the players, never over one.
    if (world.tapped) {
      const m = world.tapped;
      markerGlyph(ctx, m, t, true);
      avoid.rects.push({ x: m.sx - 18, y: m.sy - 18, w: 36, h: 36, own: markerOwn(m) });
      next.push({ kind: "focus", sx: m.sx, sy: m.sy });
    } else if (focus && (focus.kind === "gate" || focus.kind === "beacon")) {
      const [sx, sy] = toScreen(v, f, focus.x + 0.5, focus.z + 0.5);
      if (focus.kind === "gate") gateGlyph(ctx, sx, sy, true, t, true);
      else beaconGlyph(ctx, sx, sy, t, true);
      if (focus.label) labels.push({ txt: focus.label, x: sx, y: sy, pr: -1, side: 18 });
      next.push({ kind: "focus", sx, sy });
    }

    if (st.ov.players && st.players) {
      for (const p of playersIn(st.players.players, dim)) {
        if (p === who) continue; // the card's own scanner draws itself, on top
        const [sx, sy] = toScreen(v, f, p.x, p.z);
        if (off(sx, sy)) continue;
        playerDisc(ctx, sx, sy, p, steel, t, false, false);
        avoid.rects.push({ x: sx - 12, y: sy - 12, w: 24, h: 24, own: `p:${p.xuid}` });
        labels.push({ txt: p.gamertag, x: sx, y: sy - 8, pr: 0, own: `p:${p.xuid}` });
      }
    }

    // The thing the card is about, on top, with its label first in line.
    if (focus && focus.kind !== "gate" && focus.kind !== "beacon") {
      const [sx, sy] = toScreen(v, f, focus.x + 0.5, focus.z + 0.5);
      if (focus.kind === "death") {
        const e: MinecraftTimelineEvent = {
          kind: "death",
          xuid: trail?.player ?? "",
          gamertag: trail?.gamertag ?? "",
          at: focus.at ?? 0,
          dim,
          x: focus.x,
          y: focus.y,
          z: focus.z,
          cause: focus.cause,
          killer: focus.killer,
        };
        markerGlyph(ctx, { type: "event", e, x: focus.x, z: focus.z, sx, sy, pr: -1 }, t, true);
      } else if (focus.kind === "player") {
        const p = {
          xuid: trail?.player ?? "",
          gamertag: focus.label || trail?.gamertag || "?",
          dim,
          x: focus.x,
          y: focus.y ?? 0,
          z: focus.z,
          at: focus.at ?? 0,
          online: false,
        };
        playerDisc(ctx, sx, sy, p, steel, t, true, false);
      } else if (focus.kind === "scan") {
        // Where they are now when the live route has them, else where Dave last saw them.
        const at = who && who.dim === dim ? who : null;
        const [px, py] = at ? toScreen(v, f, at.x, at.z) : [sx, sy];
        const p = at ?? {
          xuid: trail?.player ?? "",
          gamertag: focus.label || "?",
          dim,
          x: focus.x,
          y: focus.y ?? 0,
          z: focus.z,
          at: focus.at ?? 0,
          online: false,
        };
        playerDisc(ctx, px, py, p, steel, t, true, false);
        const plate = at ? scanPlate(at) : null;
        labels.push({
          txt: plate ?? p.gamertag,
          short: plate ? p.gamertag : undefined,
          x: px,
          y: py - 8,
          pr: -1,
          own: `p:${p.xuid}`,
        });
        next.push({ kind: "focus", sx: px, sy: py });
      } else if (focus.kind === "structure") {
        structGlyph(ctx, sx, sy, focus.label.toLowerCase().replace(/\s+/g, "_"), t, true);
      } else if (focus.kind === "bed") {
        bedGlyph(ctx, sx, sy, focus.spawn ?? "bed", steel, t, true);
      } else if (focus.kind === "villager") {
        villagerDisc(ctx, sx, sy, focus.label.split(" ")[0] ?? "", t, true);
      } else if (focus.kind === "pet") {
        mobTile(ctx, sx, sy, true, null, t, true);
      } else {
        spotMark(ctx, sx, sy, v.s, false, t);
      }
      if (focus.kind !== "scan") {
        if (focus.label) labels.push({ txt: focus.label, x: sx, y: sy - 8, pr: -1 });
        next.push({ kind: "focus", sx, sy });
      }
    }

    const scale = scaleRect(ctx, v.s, f);
    placeLabels(ctx, labels, [scale], f, t, avoid);
    drawScale(ctx, scale, t);
    hits.current = next;
  }, [want, dim, slot, focus, trail]);

  useEffect(() => {
    let raf = 0;
    const loop = () => {
      if (dirty.current) {
        dirty.current = false;
        draw();
      }
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [draw]);

  // ---- gestures: one finger is the chat's, two pinch, a tap picks or opens ----

  const ptrs = useRef(new Map<number, { x: number; y: number; x0: number; y0: number }>());
  const gesture = useRef({
    moved: false,
    pinched: false,
    pinch: null as null | { d: number; s: number },
  });

  const local = (x: number, y: number): [number, number] => {
    const r = mapEl.current?.getBoundingClientRect();
    return [x - (r?.left ?? 0), y - (r?.top ?? 0)];
  };

  function onPointerDown(e: ReactPointerEvent<HTMLDivElement>) {
    if (ptrs.current.size === 0) gesture.current = { moved: false, pinched: false, pinch: null };
    ptrs.current.set(e.pointerId, { x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY });
    if (ptrs.current.size === 2) {
      const [a, b] = [...ptrs.current.values()];
      if (a && b) {
        gesture.current.pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, s: view.current.s };
        gesture.current.pinched = true;
      }
    }
  }

  function onPointerMove(e: ReactPointerEvent<HTMLDivElement>) {
    const p = ptrs.current.get(e.pointerId);
    if (!p) return;
    const dx = e.clientX - p.x;
    const dy = e.clientY - p.y;
    p.x = e.clientX;
    p.y = e.clientY;
    const g = gesture.current;
    if (Math.hypot(p.x - p.x0, p.y - p.y0) > MOVE_SLOP_PX) g.moved = true;
    if (ptrs.current.size >= 2 && g.pinch) {
      const [a, b] = [...ptrs.current.values()];
      if (!a || !b) return;
      const [mx, my] = local((a.x + b.x) / 2, (a.y + b.y) / 2);
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      const factor = (g.pinch.s * dist) / g.pinch.d / view.current.s;
      view.current = zoomAt(view.current, frame.current, factor, mx, my);
      redraw();
    } else if (e.pointerType === "mouse" && g.moved) {
      // A mouse drag has no chat scroll to give way to; a finger's drag is the chat's.
      view.current = {
        ...view.current,
        x: view.current.x - dx / view.current.s,
        z: view.current.z - dy / view.current.s,
      };
      redraw();
    }
  }

  function onPointerUp(e: ReactPointerEvent<HTMLDivElement>) {
    if (!ptrs.current.delete(e.pointerId)) return;
    const g = gesture.current;
    if (ptrs.current.size < 2) g.pinch = null;
    // A cancel is the browser taking the gesture for the chat's scroll: never a tap.
    if (e.type !== "pointerup" || g.moved || g.pinched || ptrs.current.size > 0) return;
    const [sx, sy] = local(e.clientX, e.clientY);
    tap(sx, sy);
  }

  useEffect(() => {
    const el = mapEl.current;
    if (!el) return;
    // A trackpad pinch arrives as ctrl+wheel; a plain wheel scrolls the chat.
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      const r = el.getBoundingClientRect();
      view.current = zoomAt(
        view.current,
        frame.current,
        e.deltaY < 0 ? 1.25 : 0.8,
        e.clientX - r.left,
        e.clientY - r.top,
      );
      redraw();
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [redraw]);

  function openFull() {
    const [cx, cz] = toWorld(view.current, frame.current, frame.current.w / 2, frame.current.h / 2);
    const zoom = clamp(Math.round(-Math.log2(view.current.s)), ZOOM_MIN, ZOOM_MAX);
    // A villager or pet card opens the full map with that layer on (they're off there).
    const show =
      focus?.kind === "villager" ? "villagers" : focus?.kind === "pet" ? "pets" : undefined;
    openMinecraftMap(
      focus
        ? { slot, dim, x: focus.x, z: focus.z, zoom, mark: true, show }
        : { slot, dim, x: Math.floor(cx), z: Math.floor(cz), zoom, mark: false },
    );
  }

  function tap(sx: number, sy: number) {
    const hit = hitTest(hits.current, sx, sy);
    if (hit?.kind === "focus") return setPicked(null);
    if (hit?.kind === "marker") {
      const shown = markerShown(hit.m, dim, now, marks);
      if (shown) return setPicked(shown);
    }
    if (hit?.kind === "cluster") {
      const to = clusterTarget(hit.members, view.current.s);
      if (to) {
        view.current = to;
        redraw();
        return;
      }
    }
    openFull();
  }

  async function copy(x: number, z: number) {
    const txt = `${x} ${z}`;
    try {
      await navigator.clipboard.writeText(txt);
      setCopied(`Copied X Z: ${txt}`);
    } catch {
      setCopied(`Couldn't reach the clipboard — ${txt}`);
    }
  }
  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(null), COPIED_MS);
    return () => clearTimeout(t);
  }, [copied]);

  const mine = focusedMarker(marks, dim, focus);
  const who = scanner(players, focus);
  const shown =
    picked ??
    (who
      ? scannerShown(who, now)
      : mine.gate
        ? gateShown(mine.gate)
        : mine.beacon
          ? beaconShown(mine.beacon, marks?.beacons ?? [])
          : focus
            ? focusShown(focus, dim, trail?.gamertag ?? "", now)
            : null);
  // Until the box says who's on, the card claims nothing about being live.
  const status =
    !players && !unreachable
      ? LOADING
      : statusLine({
          live: players?.live ?? false,
          loaded: card.loaded,
          online: players ? players.players.filter((p) => p.online).length : 0,
          worldName: card.world || "This world",
          lastPlayed: null,
          unreachable,
          tilesVisible: tiles.visible,
          tilesPending: tiles.pending,
          dim,
          explored: true,
        });
  const key = LEGEND[dim][0]?.[1] ?? [128, 128, 128];
  const title = `${card.world || `Slot ${slot.slice(4)}`} · ${dimName(dim)}`;
  const nether = shown?.dim === "nether";
  const [ox, oz] = shown ? overworldSide(shown.x, shown.z) : [0, 0];

  return (
    <div className="tv-mc">
      <div className="tv-mc-head">
        <MapIcon size={16} />
        <span className="tv-mc-title">
          <b>{title}</b> · {dim === "nether" ? "Biomes" : "Surface"}
        </span>
        <button
          type="button"
          className="tv-mc-expand"
          aria-label="Open the full map"
          onClick={openFull}
        >
          <ExpandIcon size={20} />
        </button>
      </div>
      <div
        className="mc-map-card"
        ref={mapEl}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        role="img"
        aria-label={`Map of ${title}${shown ? `, showing ${shown.title} at X ${shown.x}, Z ${shown.z}` : ""}. Pinch to zoom; tap to open the full map.`}
      >
        <canvas ref={canvas} className="mc-map-canvas" />
      </div>
      <div className="tv-mc-foot">
        <p className={`tv-mc-status ${status.tone}`}>
          <span
            className={`mc-dot mc-dot-${status.tone === "spin" ? "ok" : status.tone}`}
            aria-hidden="true"
          />
          <span>
            <b>{status.head}</b> · {status.sub}
          </span>
        </p>
        {shown && (
          <div className="tv-mc-det">
            <div className="tv-mc-det-h">
              <span
                className={`tv-mc-det-ic${shown.tone ? ` ${shown.tone}` : ""}`}
                aria-hidden="true"
              >
                {shown.icon}
              </span>
              <div className="tv-mc-det-tx">
                <div className="tv-mc-det-t">{shown.title}</div>
                <div className="tv-mc-det-s">
                  {shown.pill && (
                    <>
                      <span
                        className={`mc-map-state ${shown.pill === "open" ? "open" : shown.pill === "dormant" ? "dorm" : "prot"}`}
                      >
                        {shown.pill}
                      </span>
                      {" · "}
                    </>
                  )}
                  {shown.sub}
                </div>
              </div>
            </div>
            <div className="tv-mc-coord">
              <span className="tv-mc-xyz">
                X <b>{shown.x}</b>
                {shown.y !== null && (
                  <>
                    {" "}
                    · Y <b>{shown.y}</b>
                  </>
                )}{" "}
                · Z <b>{shown.z}</b>
              </span>
              <button
                type="button"
                className="tv-mc-copy"
                onClick={() => void copy(shown.x, shown.z)}
              >
                <CopyIcon size={18} />
                Copy X Z
              </button>
            </div>
            {shown.scan && <ScanLines scan={shown.scan} />}
            {nether && (
              <div className="tv-mc-alt">
                Overworld side:{" "}
                <b>
                  X {ox} · Z {oz}
                </b>
              </div>
            )}
          </div>
        )}
        {copied && (
          <output className="tv-mc-copied" aria-live="polite">
            {copied}
          </output>
        )}
        <fieldset className="tv-mc-tog" aria-label="Show on the map">
          {CHIPS.filter((c) => c.id !== "trails" || trail).map((c) => (
            <button
              key={c.id}
              type="button"
              className="tv-mc-chip"
              aria-pressed={ov[c.id]}
              onClick={() => setOv((o) => ({ ...o, [c.id]: !o[c.id] }))}
            >
              {c.label}
            </button>
          ))}
        </fieldset>
        <div className="tv-mc-lg">
          <span className="tv-mc-lg-i">
            <i style={{ background: `rgb(${key.join(",")})` }} />
            Explored
          </span>
          <span className="tv-mc-lg-i">
            <i style={{ background: `rgb(${asSurvey(key)})` }} />
            Satellite survey
          </span>
          {ov.trails && trail && (
            <span className="tv-mc-lg-i">
              <RouteIcon size={14} />
              Trail
            </span>
          )}
          <span className="tv-mc-lg-i death">
            <SkullIcon size={14} />
            <span>Death</span>
          </span>
          <span className="tv-mc-lg-i">
            <CastleIcon size={14} />
            Structure
          </span>
          {ov.players && (
            <span className="tv-mc-lg-i">
              <UserIcon size={14} />
              Player
            </span>
          )}
          {ov.beacons && (
            <span className="tv-mc-lg-i bea">
              <ShieldCheckIcon size={14} />
              Beacon
            </span>
          )}
          {ov.gates && (
            <span className="tv-mc-lg-i gate">
              <PortalIcon size={14} />
              Gate
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
