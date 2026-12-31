// dev:mock fixtures for the RPG (docs/plans/SCIFI_RPG_PLAN.md §11): the owner routes, faked
// in the exact shapes the contract fixes so the PWA can be built before the runner lands. Two
// games: "The Lantern job", where the owner plays Rook and the scene waits on him, and "Dust
// and debts", an AI-only table that plays a line every few seconds while it is open.
//
// The hidden boards live in this module's closure, never in a game's state, as they live in
// `app.rpg_hidden_rolls` on the box: a read of the game can never carry one.

import type {
  RpgCastMember,
  RpgCharacter,
  RpgEntry,
  RpgGame,
  RpgNewGame,
  RpgOutcome,
  RpgPending,
  RpgPersona,
  RpgPicture,
  RpgRollEntry,
  RpgSeat,
  RpgSeatLink,
  RpgSheet,
  RpgTalkTo,
  RpgVoices,
  RpgVoicesIn,
} from "./client";
import {
  resetMockRpgCampaign,
  rpgCampaignRoute,
  setMockCampaignBusy,
  setMockGameMaker,
} from "./mockRpgCampaign";

const PERSONAS: RpgPersona[] = [
  { name: "game_master", label: "Vesper", roles: ["gm"] },
  { name: "jerv", label: "Jerv", roles: ["player"] },
  { name: "minecraft_dave", label: "Minecraft_Dave", roles: ["player"] },
  { name: "crew", label: "The character itself", roles: ["player"] },
];

const AT = "2026-12-08T19:00:00Z";
const ATTRS: Record<string, string[]> = {
  insight: ["scan", "hack", "patch", "fix"],
  prowess: ["fly", "sneak", "fight", "wreck"],
  resolve: ["sense", "lead", "bargain", "charm"],
};

function sheet(name: string, playbook: string, dots: Record<string, number>, stress = 0): RpgSheet {
  const actions = Object.fromEntries(
    Object.values(ATTRS)
      .flat()
      .map((a) => [a, dots[a] ?? 0]),
  );
  return {
    name,
    playbook,
    actions,
    stress,
    trauma: [],
    harm: { "1": [], "2": [], "3": [] },
    xp: { insight: 0, prowess: 0, resolve: 0, playbook: 0 },
    abilities: [],
    dead: false,
  };
}

function ship() {
  return {
    name: "The Magpie",
    hull: { name: "Hull", segments: 6, filled: 1 },
    systems: { drive: 2, comms: 1, weapons: 1 },
    credits: 4,
    heat: 2,
  };
}

function state(seats: RpgSeat[], clocks: RpgGame["state"]["clocks"], title: string) {
  return {
    version: 1,
    scene: { title, number: 1, summary_so_far: "" },
    spotlight: null,
    seats,
    clocks,
    ship: ship(),
    pending: null,
    queued: false,
    budget: { turns: 0, turn_cap: 120, started_at: AT },
  } as RpgGame["state"];
}

let mockPending = 0;
function pid(): string {
  mockPending += 1;
  return `p${mockPending}`;
}

function now(): string {
  return new Date().toISOString();
}

interface Table {
  game: RpgGame;
  transcript: RpgEntry[];
  /** The shuffled faces of the roll the owner is picking: the server's secret. */
  boards: number[][] | null;
  picks: number[];
  zeroPool: boolean;
  /** The AI-only table's script position and when it last played a line. */
  beat: number;
  lastBeat: number;
  /** A new game's opening, played when it is started (a game is created in `setup`). */
  opening?: (() => void) | undefined;
}

function lanternTable(): Table {
  const seats: RpgSeat[] = [
    { seat: "gm", kind: "persona", persona: "game_master" },
    {
      seat: "s1",
      kind: "owner",
      persona: "crew",
      character_id: 1,
      sheet: sheet("Rook", "Pilot", { fly: 2, sneak: 1, scan: 1, fight: 1, charm: 1, sense: 1 }, 2),
    },
    {
      seat: "s2",
      kind: "persona",
      persona: "minecraft_dave",
      character_id: 2,
      sheet: sheet(
        "Dave",
        "Mechanic",
        { fix: 2, patch: 1, wreck: 1, scan: 1, lead: 1, sense: 1 },
        5,
      ),
    },
    {
      seat: "s3",
      kind: "persona",
      persona: "crew",
      character_id: 3,
      sheet: sheet("Sable", "Face", { bargain: 2, charm: 2, sense: 1, sneak: 1, hack: 1 }, 1),
    },
    { seat: "s4", kind: "empty" },
  ];
  const game: RpgGame = {
    id: 1,
    campaign_id: 1,
    kind: "starter",
    title: "The Lantern job",
    status: "waiting",
    sessions: 1,
    updated_at: AT,
    state: state(
      seats,
      [
        { id: "c1", name: "Corvex patrol arrives", segments: 6, filled: 3, thread_note_id: null },
        { id: "c2", name: "Lantern's reactor", segments: 4, filled: 1, thread_note_id: null },
        { id: "c3", name: "Crack the vault", segments: 8, filled: 5, thread_note_id: null },
      ],
      "The Lantern job",
    ),
  };
  game.state.spotlight = { seat: "s1", since: AT };
  game.state.pending = { id: pid(), seat: "s1", type: "move" };
  return {
    game,
    transcript: [
      { t: "scene", number: 1, title: "The Lantern job", at: AT },
      {
        t: "narration",
        seat: "gm",
        text: "The Lantern hangs dead in the dust, a Synod relic barge with its lights out. The Magpie's grapples bite. Somewhere aft, a reactor ticks like a cooling engine.",
        at: AT,
      },
      {
        t: "speech",
        seat: "s2",
        text: "“Give me ninety seconds with the bulkhead and a pry bar. Maybe sixty. Don't touch anything blinking.”",
        at: AT,
      },
      {
        t: "roll",
        seat: "s2",
        roll: "action",
        action: "fix",
        position: "risky",
        effect: "standard",
        dice: [6, 4],
        kept: 6,
        outcome: "success",
        pool: 2,
        pushed: false,
        bargain: false,
        helped: false,
        picked_by: "engine",
        at: AT,
      },
      {
        t: "change",
        kind: "clock",
        detail: { clock: "c3", name: "Crack the vault", ticks: 2, filled: 5 },
        at: AT,
      },
      {
        t: "narration",
        seat: "gm",
        text: "The bulkhead groans open. Behind it, the vault, and someone's already been at it. Then the Corvex beacon pings on the long scope. Rook, the helm is yours.",
        at: AT,
      },
    ],
    boards: null,
    picks: [],
    zeroPool: false,
    beat: 0,
    lastBeat: 0,
  };
}

// Each line gets its `at` when it plays.
const DUST_SCRIPT: RpgEntry[] = [
  {
    t: "narration",
    seat: "gm",
    text: "A woman steps out of the vault with a cargo tag in her teeth and a pistol low. “Finders keepers, Magpies.”",
    at: "",
  },
  {
    t: "speech",
    seat: "s3",
    text: "“Split it three ways and nobody bleeds. You've seen the Corvex scope, same as us.”",
    at: "",
  },
  {
    t: "roll",
    seat: "s3",
    roll: "action",
    action: "bargain",
    position: "risky",
    effect: "standard",
    dice: [5, 3],
    kept: 5,
    outcome: "partial",
    pool: 2,
    pushed: false,
    bargain: false,
    helped: false,
    picked_by: "engine",
    at: "",
  },
  {
    t: "narration",
    seat: "gm",
    text: "She lowers the pistol a hand's width. “Half. And your mechanic carries it.”",
    at: "",
  },
  {
    t: "change",
    kind: "clock",
    detail: { clock: "c1", name: "Corvex patrol arrives", ticks: 1, filled: 4 },
    at: "",
  },
  { t: "speech", seat: "s2", text: "“Course I carry it. I always carry it.”", at: "" },
];

function dustTable(): Table {
  const seats: RpgSeat[] = [
    { seat: "gm", kind: "persona", persona: "game_master" },
    {
      seat: "s1",
      kind: "persona",
      persona: "crew",
      character_id: 4,
      sheet: sheet("Vex", "Pilot", { fly: 2, sneak: 1, fight: 1, scan: 1, sense: 1, lead: 1 }, 2),
    },
    {
      seat: "s2",
      kind: "persona",
      persona: "minecraft_dave",
      character_id: 2,
      sheet: sheet(
        "Dave",
        "Mechanic",
        { fix: 2, patch: 1, wreck: 1, scan: 1, lead: 1, sense: 1 },
        5,
      ),
    },
    {
      seat: "s3",
      kind: "persona",
      persona: "crew",
      character_id: 3,
      sheet: sheet("Sable", "Face", { bargain: 2, charm: 2, sense: 1, sneak: 1, hack: 1 }, 1),
    },
    { seat: "s4", kind: "empty" },
  ];
  const game: RpgGame = {
    id: 2,
    campaign_id: 2,
    kind: "starter",
    title: "Dust and debts",
    status: "playing",
    sessions: 1,
    updated_at: AT,
    state: state(
      seats,
      [
        { id: "c1", name: "Corvex patrol arrives", segments: 6, filled: 5, thread_note_id: null },
        { id: "c2", name: "Lantern's reactor", segments: 4, filled: 1, thread_note_id: null },
      ],
      "Dust and debts",
    ),
  };
  game.state.spotlight = { seat: "s3", since: AT };
  return {
    game,
    transcript: [
      { t: "scene", number: 1, title: "Dust and debts", at: AT },
      {
        t: "narration",
        seat: "gm",
        text: "The vault door is open a crack. Corvex is five ticks out and closing.",
        at: AT,
      },
    ],
    boards: null,
    picks: [],
    zeroPool: false,
    beat: 0,
    lastBeat: Date.now(),
  };
}

let tables: Table[] | null = null;
function all(): Table[] {
  tables ??= [lanternTable(), dustTable()];
  return tables;
}

/** Fresh fixtures, for tests. */
// Each game's scene pictures and switch, as `app.rpg_pictures` and `rpg_games.pictures` hold
// them on the box. A painted picture here is a gradient: the mock has no image model.
let pictures = new Map<number, { on: boolean; list: RpgPicture[] }>();
const MOCK_PICTURE = `data:image/svg+xml;utf8,${encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" width="768" height="448"><defs>' +
    '<linearGradient id="g" x2="0" y2="1"><stop offset="0" stop-color="#1b2540"/>' +
    '<stop offset="1" stop-color="#c07a3a"/></linearGradient></defs>' +
    '<rect width="768" height="448" fill="url(#g)"/></svg>',
)}`;

function picturesOf(game: number): { on: boolean; list: RpgPicture[] } {
  let got = pictures.get(game);
  if (!got) {
    got = { on: true, list: [] };
    pictures.set(game, got);
  }
  return got;
}

function picturesRoute(
  game: RpgGame,
  lines: number,
  rest: string,
  method: string,
  init: RequestInit | undefined,
  json: Json,
): Response | null {
  const mine = picturesOf(game.id);
  if (rest === "pictures" && method === "GET") {
    return json({ available: true, on: mine.on, painting: false, pictures: mine.list });
  }
  if (rest === "pictures/on" && method === "PUT") {
    mine.on = (JSON.parse(String(init?.body ?? "{}")) as { on: boolean }).on;
    return json({ on: mine.on });
  }
  if (rest === "pictures" && method === "POST") {
    const made: RpgPicture = {
      id: mine.list.length + 1,
      at: Math.max(0, lines - 1),
      source: "asked",
      status: "ready",
      reason: null,
      url: MOCK_PICTURE,
      created_at: new Date().toISOString(),
    };
    mine.list.push(made);
    return json(made, 202);
  }
  return null;
}

// Voiced play: the table's voices and each game's switch, as `app.settings` and
// `rpg_games.voice` hold them. The mock reads a GM line in Vesper's voice and a crew line in
// its character's, without the box's who-says-what.
let voiceOn = new Map<number, boolean>();
let voices: RpgVoices = mockVoices();

function mockVoices(): RpgVoices {
  return {
    gm: { voice: "kokoro-bf_emma", pitch: 0, speed: 1 },
    npc: {
      female: ["kokoro-af_bella", "kokoro-bf_isabella"],
      male: ["kokoro-am_michael", "kokoro-bm_george"],
    },
    characters: [
      {
        id: 1,
        name: "Rook",
        voice: "kokoro-am_fenrir",
        narration_pitch: 0,
        speaking_pitch: 0,
        chosen: false,
      },
    ],
  };
}

// The campaign's NPCs, as the Cast sheet reads them.
let cast = mockCast();

function mockCast(): Map<string, RpgCastMember> {
  return new Map([
    [
      "mara-voss",
      {
        key: "mara-voss",
        name: "Mara Voss",
        voice: "kokoro-af_bella",
        own: false,
        idea: "The voice of Mara Voss, a woman in a science-fiction game.",
      },
    ],
  ]);
}

function voicesRoute(method: string, init: RequestInit | undefined, json: Json): Response {
  if (method === "PUT") {
    const body = JSON.parse(String(init?.body ?? "{}")) as RpgVoicesIn;
    if (body.gm) voices.gm = { ...voices.gm, ...body.gm };
    if (body.npc) voices.npc = { ...voices.npc, ...body.npc };
    for (const [id, v] of Object.entries(body.characters ?? {})) {
      voices.characters = voices.characters.map((c) =>
        String(c.id) === id ? { ...c, ...(v ?? {}), chosen: v !== null } : c,
      );
    }
  }
  return json(voices);
}

function voiceRoute(
  game: RpgGame,
  transcript: RpgEntry[],
  rest: string,
  method: string,
  url: URL,
  init: RequestInit | undefined,
  json: Json,
): Response | null {
  if (rest === "voice/on" && method === "PUT") {
    voiceOn.set(game.id, (JSON.parse(String(init?.body ?? "{}")) as { on: boolean }).on);
    return json({ on: voiceOn.get(game.id) });
  }
  if (rest === "cast" && method === "GET") {
    return json({
      npcs: [...cast.values()],
      can_make: true,
      making: [],
    });
  }
  const castKey = /^cast\/([^/]+)$/.exec(rest)?.[1];
  if (castKey && method === "PUT") {
    const key = decodeURIComponent(castKey);
    const had = cast.get(key);
    if (!had) return json({ detail: "There is no such NPC in this campaign." }, 404);
    const { voice } = JSON.parse(String(init?.body ?? "{}")) as { voice: string };
    const next = { ...had, voice, own: voice.startsWith("qwen3-") && voice.includes("clone-") };
    cast.set(key, next);
    return json(next);
  }
  if (rest !== "voice" || method !== "GET") return null;
  const start = Number(url.searchParams.get("start") ?? 0);
  const lines = transcript.flatMap((e, at) => {
    if (at < start || (e.t !== "narration" && e.t !== "speech")) return [];
    const gm = e.seat === "gm";
    const p = gm ? voices.gm : voices.characters[0];
    return [
      {
        at,
        parts: [
          {
            who: gm ? "Vesper" : (p as { name: string }).name,
            voice: p?.voice ?? voices.gm.voice,
            pitch: 0,
            speed: voices.gm.speed,
            text: e.text,
          },
        ],
      },
    ];
  });
  return json({
    available: true,
    on: voiceOn.get(game.id) ?? false,
    next: transcript.length,
    lines,
  });
}

export function resetMockRpg(): void {
  voiceOn = new Map();
  voices = mockVoices();
  cast = mockCast();
  pictures = new Map();
  tables = null;
  links = [];
  mockPending = 0;
  resetMockRpgCampaign();
}

/** A campaign's new game, seated as the setup asked, in `setup` as the box creates it. Starting
 *  it plays the opening: the GM frames the scene, then the first crew seat has the spotlight
 *  (and the owner's move, when it is his). */
function newTable(
  campaignId: number,
  title: string,
  g: RpgNewGame,
  roster: RpgCharacter[],
): number {
  const id = Math.max(0, ...all().map((t) => t.game.id)) + 1;
  const seats: RpgSeat[] = [
    { seat: "gm", kind: "persona", persona: g.gm_persona },
    ...g.seats.map((s): RpgSeat => {
      const who = roster.find((c) => c.id === s.character_id);
      return s.kind === "empty" || !who
        ? { seat: s.seat, kind: "empty" }
        : {
            seat: s.seat,
            kind: s.kind,
            character_id: who.id,
            sheet: structuredClone(who.sheet),
            ...(s.persona ? { persona: s.persona } : {}),
          };
    }),
  ];
  const game: RpgGame = {
    id,
    campaign_id: campaignId,
    kind: g.kind,
    title,
    status: "setup",
    sessions: 0,
    updated_at: now(),
    state: state(seats, [], title),
  };
  const table: Table = {
    game,
    transcript: [],
    boards: null,
    picks: [],
    zeroPool: false,
    beat: DUST_SCRIPT.length,
    lastBeat: Date.now(),
  };
  table.opening = () => {
    game.status = "playing";
    game.sessions = 1;
    const first = seats.find((s) => s.seat !== "gm" && s.kind !== "empty");
    if (first) game.state.spotlight = { seat: first.seat, since: now() };
    if (first?.kind === "owner") {
      game.status = "waiting";
      game.state.pending = { id: pid(), seat: first.seat, type: "move" };
    }
    table.transcript.push(
      { t: "scene", number: 1, title, at: now() },
      {
        t: "narration",
        seat: "gm",
        text: "The Magpie drops out of the lane into a field of dead ships. Somewhere out there is the job.",
        at: now(),
      },
    );
  };
  all().push(table);
  return id;
}

setMockGameMaker(newTable);
setMockCampaignBusy((campaignId) =>
  all().some((t) => t.game.campaign_id === campaignId && t.game.status !== "done"),
);

function shuffle(faces: number[]): number[] {
  const a = faces.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j] as number, a[i] as number];
  }
  return a;
}

function push(t: Table, entry: RpgEntry): void {
  t.transcript.push(entry);
  t.game.updated_at = entry.at;
}

function seat(t: Table, id: string): RpgSeat | undefined {
  return t.game.state.seats.find((s) => s.seat === id);
}

function outcomeOf(dice: number[], zeroPool: boolean): [number, RpgOutcome] {
  const kept = zeroPool ? Math.min(...dice) : Math.max(...dice);
  if (!zeroPool && dice.filter((d) => d === 6).length >= 2) return [kept, "critical"];
  return [kept, kept === 6 ? "success" : kept >= 4 ? "partial" : "bad"];
}

function stress(t: Table, seatId: string, by: number): void {
  const s = seat(t, seatId);
  if (!s?.sheet) return;
  s.sheet.stress = Math.min(9, s.sheet.stress + by);
  push(t, {
    t: "change",
    kind: "stress",
    seat: seatId,
    detail: { by, stress: s.sheet.stress },
    at: now(),
  });
}

function startPick(t: Table, pool: number): void {
  const count = pool <= 0 ? 2 : pool;
  t.boards = Array.from({ length: count }, () => shuffle([1, 2, 3, 4, 5, 6]));
  t.picks = [];
  t.zeroPool = pool <= 0;
}

function afterMove(t: Table, seatId: string, text: string): void {
  push(t, { t: "speech", seat: seatId, text, at: now() });
  push(t, {
    t: "narration",
    seat: "gm",
    text: "The Magpie shudders off the Lantern's hull as the patrol's running lights crest the dust. Threading the wreck field at this speed is risky.",
    at: now(),
  });
  t.game.state.pending = {
    id: pid(),
    seat: seatId,
    type: "roll",
    roll: "action",
    action: "fly",
    position: "risky",
    effect: "standard",
    why: "Corvex is close and the wreck field is tight.",
    stage: "choose",
    options: {
      push: true,
      bargain: "Corvex gets a clean look at the Magpie's transponder.",
      trade: ["effect", "position"],
      help_offers: ["s2"],
    },
    pool: null,
    sides: 6,
    picks: null,
    picked: 0,
  };
}

function afterRoll(t: Table, entry: RpgRollEntry): void {
  push(t, entry);
  const st = t.game.state;
  if (entry.roll === "action" && entry.outcome !== "success" && entry.outcome !== "critical") {
    push(t, {
      t: "narration",
      seat: "gm",
      text:
        entry.outcome === "partial"
          ? "You clear the field, but a spar of the Lantern rakes the Magpie's flank and the console spits sparks into your hands."
          : "The Magpie clips a dead hull hard. Alarms everywhere, and the console bursts into flame under your hands.",
      at: now(),
    });
    st.pending = {
      id: pid(),
      seat: entry.seat,
      type: "roll",
      roll: "resist",
      attribute: "prowess",
      consequence: "Level 2 harm: Burned hands",
      stage: "choose",
    };
    return;
  }
  push(t, {
    t: "narration",
    seat: "gm",
    text: "The Magpie slips between two dead hulls and the patrol's scope loses you in the clutter.",
    at: now(),
  });
  const clock = st.clocks.find((c) => c.id === "c1");
  if (clock) clock.filled = Math.max(0, clock.filled - 1);
  push(t, {
    t: "speech",
    seat: "s2",
    text: "“Nice flying. Now nobody breathe on the reactor.”",
    at: now(),
  });
  st.pending = { id: pid(), seat: entry.seat, type: "move" };
}

function pickRoute(t: Table, p: RpgPending, section: number, json: Json): Response {
  // The mock table plays the dice-pool rules only.
  if (p.type !== "roll" || p.roll === "check" || p.stage !== "pick" || !t.boards) {
    return json({ detail: "Nothing to pick." }, 409);
  }
  const board = t.boards[t.picks.length];
  if (!board || section < 0 || section >= board.length) {
    return json({ detail: "Pick a section on the board." }, 422);
  }
  const face = board[section] as number;
  t.picks.push(face);
  p.picked = t.picks.length;
  if (t.picks.length < t.boards.length) return json({ face, faces: board, done: false });
  const [kept, outcome] = outcomeOf(t.picks, t.zeroPool);
  const roll: RpgRollEntry =
    p.roll === "action"
      ? {
          t: "roll",
          seat: p.seat,
          roll: "action",
          action: p.action,
          position: p.position,
          effect: p.effect,
          dice: t.picks.slice(),
          kept,
          outcome,
          pool: p.pool ?? 0,
          picked_by: "owner",
          at: now(),
        }
      : {
          t: "roll",
          seat: p.seat,
          roll: p.roll,
          dice: t.picks.slice(),
          kept,
          outcome,
          picked_by: "owner",
          at: now(),
        };
  t.boards = null;
  t.game.state.pending = null;
  if (p.roll === "resist") {
    push(t, roll);
    const paid = outcome === "critical" ? -1 : 6 - kept;
    stress(t, p.seat, paid);
    push(t, {
      t: "narration",
      seat: "gm",
      text: "You slap the fire out with your sleeves and keep your hands on the stick. It stings, nothing worse.",
      at: now(),
    });
    t.game.state.pending = { id: pid(), seat: p.seat, type: "move" };
  } else {
    afterRoll(t, roll);
  }
  return json({ face, faces: board, done: true, roll });
}

/** One line of the AI-only table per few seconds, while it is playing. */
function advance(t: Table): void {
  if (t.game.status !== "playing" || ownerSeatOf(t)) return;
  const due = Math.floor((Date.now() - t.lastBeat) / 4000);
  for (let i = 0; i < due && t.beat < DUST_SCRIPT.length; i++) {
    const line = DUST_SCRIPT[t.beat] as RpgEntry;
    push(t, { ...line, at: now() });
    if (line.t === "change") {
      const clock = t.game.state.clocks.find((c) => c.id === "c1");
      if (clock) clock.filled = Math.min(clock.segments, clock.filled + 1);
    }
    t.beat += 1;
    const next = DUST_SCRIPT[t.beat];
    const spot = next && "seat" in next && next.seat ? next.seat : "gm";
    t.game.state.spotlight = { seat: spot === "gm" ? "s1" : spot, since: now() };
    t.lastBeat = Date.now();
  }
}

function ownerSeatOf(t: Table): RpgSeat | undefined {
  return t.game.state.seats.find((s) => s.kind === "owner");
}

type Json = (body: unknown, status?: number) => Response;

function body(init: RequestInit | undefined): Record<string, unknown> {
  return JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
}

const LISTS = new Set([
  "/api/rpg/games",
  "/api/rpg/campaigns",
  "/api/rpg/characters",
  "/api/rpg/settings",
]);

/** The RPG home lists only Traveller's rows (owner, 2026-12-12), and this world is the
 * dice-pool game's. Tests that drive the home's lists tag their rows Traveller here; every
 * screen behind a row still reads the world as it is. */
export async function asTravellerLists(path: string, method: string, res: Response) {
  if (method !== "GET" || !LISTS.has(path) || !res.ok) return res;
  const rows = (await res.json()) as Record<string, unknown>[];
  const tagged = rows.map((r) =>
    path === "/api/rpg/games"
      ? { ...r, state: { ...(r.state as object), ruleset: "traveller" } }
      : { ...r, ruleset: "traveller" },
  );
  return new Response(JSON.stringify(tagged), {
    status: res.status,
    headers: { "Content-Type": "application/json" },
  });
}

// The context sheet's switch and levels, as the box ships them.
const LEVELS = ["none", "low", "medium", "high"] as const;
const thinking = {
  show: false,
  efforts: {
    gm: { default: "medium", levels: [...LEVELS], override: null },
    seat: { default: "low", levels: [...LEVELS], override: null },
    ask: { default: "low", levels: [...LEVELS], override: null },
    talk: { default: "low", levels: [...LEVELS], override: null },
  } as Record<
    "gm" | "seat" | "ask" | "talk",
    { default: string; levels: string[]; override: string | null }
  >,
};

export function rpgRoute(
  path: string,
  method: string,
  url: URL,
  init: RequestInit | undefined,
  json: Json,
): Response {
  if (path === "/api/rpg/personas") return json(PERSONAS);
  if (path === "/api/rpg/thinking") {
    if (method === "PUT") {
      const body = JSON.parse(String(init?.body ?? "{}")) as {
        show?: boolean;
        efforts?: Record<string, string | null>;
      };
      if (typeof body.show === "boolean") thinking.show = body.show;
      for (const [name, level] of Object.entries(body.efforts ?? {})) {
        const e = thinking.efforts[name as keyof typeof thinking.efforts];
        if (e) e.override = (level as typeof e.override) ?? null;
      }
    }
    return json(thinking);
  }
  if (path.startsWith("/api/rpg-seat")) return seatRoute(path, method, url, init, json);
  if (path === "/api/rpg/voices") return voicesRoute(method, init, json);
  const revoke = path.match(/^\/api\/rpg\/links\/([^/]+)$/);
  if (revoke && method === "DELETE") {
    const l = links.find((x) => x.link_id === revoke[1]);
    if (!l) return json({ detail: "No such link." }, 404);
    endLink(l, "revoked");
    return new Response(null, { status: 204 });
  }
  const other = rpgCampaignRoute(path, method, init, json);
  if (other) return other;
  if (path === "/api/rpg/games" && method === "GET") {
    return json(all().map(({ game }) => ({ ...game })));
  }
  const m = path.match(/^\/api\/rpg\/games\/(\d+)(?:\/(.+))?$/);
  const t = m ? all().find((x) => x.game.id === Number(m[1])) : undefined;
  if (!m || !t) return json({ detail: "No such game." }, 404);
  const rest = m[2] ?? "";
  const pictured = picturesRoute(t.game, t.transcript.length, rest, method, init, json);
  if (pictured) return pictured;
  const voiced = voiceRoute(t.game, t.transcript, rest, method, url, init, json);
  if (voiced) return voiced;
  if (rest === "" && method === "DELETE") {
    tables = all().filter((x) => x !== t);
    return new Response(null, { status: 204 });
  }
  if (rest === "" && method === "GET") {
    advance(t);
    const after = url.searchParams.get("after");
    const from = after === null ? 0 : Number(after) + 1;
    return json({ ...t.game, transcript: t.transcript.slice(from) });
  }
  if (rest === "pause") t.game.status = "paused";
  // The box resumes as it starts, so either plays a new game's opening.
  if ((rest === "start" || rest === "resume") && t.opening) {
    t.opening();
    t.opening = undefined;
  } else if (rest === "resume" || rest === "start") {
    t.game.status = ownerSeatOf(t) && t.game.state.pending ? "waiting" : "playing";
    t.lastBeat = Date.now();
  }
  if (["pause", "resume", "start"].includes(rest)) return json({ status: t.game.status });

  // Ask the DM: out of character, any time, and nothing lands in the game.
  if (rest === "ask" && method === "POST") {
    const q = String(body(init).text ?? "").trim();
    if (!q) return json({ detail: "Ask something." }, 422);
    // Pointing out the DM's mistake takes its last words back and has it say them again.
    const last = t.transcript.length - 1;
    const words = t.transcript[last];
    if (/wrong|skipped/i.test(q) && words?.t === "narration" && words.seat === "gm") {
      const at = new Date().toISOString();
      push(t, { t: "retract", seat: "gm", of: [last], why: "I skipped your roll.", at });
      push(t, { t: "narration", seat: "gm", text: "Roll for it first: Rook, sneak.", at });
      return json({
        answer: "You're right, I skipped your roll. Saying it again.",
        retracted: true,
      });
    }
    return json({
      retracted: false,
      answer: /push/i.test(q)
        ? "Pushing costs 2 stress and gives you an extra die or more effect. Rook can push once per roll."
        : "As far as Rook knows, the Corvex patrol sweeps this lane every few hours, and the Lantern's vault sits two decks below the bridge.",
    });
  }

  if (rest === "links" && method === "GET") {
    // Newest first, and a live link past its time shown as expired, as the box lists them.
    return json(
      links
        .filter((l) => l.game_id === t.game.id)
        .reverse()
        .map(({ token: _t, game_id: _g, ...l }) => ({
          ...l,
          status:
            l.status === "live" && Date.parse(l.expires_at) < Date.now() ? "expired" : l.status,
        })),
    );
  }
  const share = rest.match(/^seats\/(s\d)\/link$/);
  if (share && method === "POST") {
    const s = seat(t, share[1] as string);
    if (!s?.sheet || s.kind === "empty") {
      return json({ detail: "Only a crew seat with a character can be shared." }, 409);
    }
    const sent = body(init);
    const made = mintLink(t, s, Number(sent.hours ?? 24), Number(sent.turn_budget ?? 40));
    return json(
      {
        link_id: made.link_id,
        token: made.token,
        expires_at: made.expires_at,
        seat: made.seat,
        turn_budget: made.turn_budget,
      },
      201,
    );
  }

  const seatAct = rest.match(/^seats\/(s\d)\/(take|hand)$/);
  if (seatAct) {
    const s = seat(t, seatAct[1] as string);
    if (!s || s.kind === "empty") return json({ detail: "No one sits there." }, 404);
    for (const l of links) {
      if (l.game_id === t.game.id && l.seat === s.seat && l.status === "live") {
        l.status = "suspended";
      }
    }
    if (seatAct[2] === "take") {
      const held = ownerSeatOf(t);
      if (held) held.kind = "persona";
      s.kind = "owner";
      t.game.state.spotlight = { seat: s.seat, since: now() };
      t.game.state.pending = { id: pid(), seat: s.seat, type: "move" };
      t.game.status = "waiting";
    } else {
      s.kind = "persona";
      s.persona = String(body(init).persona ?? s.persona ?? "jerv");
      t.game.state.pending = null;
      t.game.status = "playing";
      t.lastBeat = Date.now();
    }
    return json({ ok: true });
  }

  if (rest === "talk") {
    const p = t.game.state.pending;
    if (!p) return json({ detail: "The game is not waiting on your seat." }, 409);
    const sent = body(init);
    const to = (sent.to as RpgTalkTo | undefined) ?? "everyone";
    push(t, {
      t: "talk",
      seat: p.seat,
      to,
      text: String(sent.text ?? "").slice(0, 4000),
      at: now(),
    });
    // As the box answers: the GM for "gm" and "everyone", then the AI seats for "ai" and "everyone".
    const ais = t.game.state.seats.filter((s) => s.seat !== "gm" && s.kind === "persona");
    const answer =
      to === "gm"
        ? ["gm"]
        : to === "ai"
          ? ais.map((s) => s.seat)
          : to === "everyone"
            ? ["gm", ...ais.map((s) => s.seat)]
            : [];
    for (const who of answer) {
      push(t, { t: "talk", seat: who, text: "Fair question. Your call.", reply: true, at: now() });
    }
    return json({ status: "accepted" }, 202);
  }

  return decide(t, rest, body(init), json);
}

/** What waits on a seat, decided: the owner's routes and a guest's (by their owner-route names)
 *  both land here, so a guest plays exactly the owner's rules. */
function decide(t: Table, rest: string, sent: Record<string, unknown>, json: Json): Response {
  const p = t.game.state.pending;
  if (!p || sent.pending_id !== p.id) return json({ detail: "That decision has passed." }, 409);
  if (rest === "say" && p.type === "move") {
    push(t, { t: "speech", seat: p.seat, text: String(sent.text ?? "").slice(0, 2000), at: now() });
    return json({ status: "accepted" }, 202);
  }
  if (rest === "move" && p.type === "move") {
    afterMove(t, p.seat, String(sent.text ?? "").slice(0, 2000));
    return json({ ok: true }, 202);
  }
  if (rest === "roll/choose" && p.type === "roll" && p.stage === "choose") {
    if (p.roll !== "action") {
      if (!sent.resist) {
        const s = seat(t, p.seat);
        s?.sheet?.harm["2"]?.push("Burned hands");
        push(t, {
          t: "change",
          kind: "harm",
          seat: p.seat,
          detail: { level: 2, description: "Burned hands" },
          at: now(),
        });
        t.game.state.pending = { id: pid(), seat: p.seat, type: "move" };
        return json({ ok: true });
      }
      const rating = (ATTRS[p.attribute] ?? []).filter(
        (a) => (seat(t, p.seat)?.sheet?.actions[a] ?? 0) > 0,
      ).length;
      startPick(t, rating);
      Object.assign(p, {
        stage: "pick",
        pool: rating,
        sides: 6,
        picks: t.boards?.length ?? 0,
        picked: 0,
      });
      return json({ ok: true });
    }
    const rating = seat(t, p.seat)?.sheet?.actions[p.action] ?? 0;
    const pool = rating + (sent.help ? 1 : 0) + (sent.push || sent.bargain ? 1 : 0);
    if (sent.push) stress(t, p.seat, 2);
    if (typeof sent.help === "string") stress(t, sent.help, 1);
    if (sent.trade === "effect") Object.assign(p, { position: "desperate", effect: "great" });
    if (sent.trade === "position") Object.assign(p, { position: "controlled", effect: "limited" });
    startPick(t, pool);
    Object.assign(p, { stage: "pick", pool, picks: t.boards?.length ?? 0, picked: 0 });
    return json({ ok: true });
  }
  if (rest === "roll/pick") return pickRoute(t, p, Number(sent.section), json);
  if (rest === "help" && p.type === "help") {
    t.game.state.pending = null;
    return json({ ok: true });
  }
  return json({ detail: "That decision has passed." }, 409);
}

// ===== Seat links (§3b): the owner mints, lists and revokes; a guest plays one seat. =====

export interface MockLink extends RpgSeatLink {
  token: string;
  game_id: number;
}

let links: MockLink[] = [];
let linkSeq = 0;

/** The mock's seat links themselves, for tests that age one past its time or spend it. */
export function mockSeatLinks(): MockLink[] {
  return links;
}

function mintLink(t: Table, s: RpgSeat, hours: number, budget: number): MockLink {
  for (const old of links) {
    if (old.game_id === t.game.id && old.seat === s.seat && old.status === "live") {
      old.status = "revoked";
    }
  }
  linkSeq += 1;
  const made: MockLink = {
    link_id: `l${linkSeq}`,
    token: `mock-seat-${linkSeq}`,
    game_id: t.game.id,
    seat: s.seat,
    expires_at: new Date(Date.now() + hours * 3_600_000).toISOString(),
    turns_used: 0,
    turn_budget: budget,
    status: "live",
    created_at: now(),
  };
  links.push(made);
  s.kind = "guest";
  // The spotlight swings to the guest, so a link opened in dev:mock has a move to make.
  t.game.state.spotlight = { seat: s.seat, since: now() };
  t.game.state.pending = { id: pid(), seat: s.seat, type: "move" };
  t.game.status = "waiting";
  return made;
}

function endLink(l: MockLink, status: "revoked" | "ended"): void {
  l.status = status;
  const t = all().find((x) => x.game.id === l.game_id);
  const s = t ? seat(t, l.seat) : undefined;
  if (s?.kind === "guest") s.kind = "owner";
}

/** The link a guest's header names, if it is live, or (`reading`) ended with its game, as the
 *  box lets a guest read the ending for a while. `demo` opens The Lantern job's Rook, so
 *  /rpg/seat#t=demo plays in dev:mock without minting first (a new tab is a fresh mock). */
function guestLink(init: RequestInit | undefined, reading: boolean): MockLink | null {
  const token = new Headers(init?.headers).get("X-Seat-Token");
  if (token === "demo" && !links.some((l) => l.token === "demo")) {
    const t = all()[0] as Table;
    const made = mintLink(t, seat(t, "s1") as RpgSeat, 24, 40);
    made.token = "demo";
  }
  const l = links.find((x) => x.token === token);
  if (!l) return null;
  if (l.status === "live" && all().find((x) => x.game.id === l.game_id)?.game.status === "done") {
    l.status = "ended";
  }
  if (l.status === "ended" && reading) return l;
  if (l.status !== "live" || Date.parse(l.expires_at) < Date.now()) return null;
  return l;
}

function seatRoute(
  path: string,
  method: string,
  url: URL,
  init: RequestInit | undefined,
  json: Json,
): Response {
  const l = guestLink(init, method === "GET");
  const t = l ? all().find((x) => x.game.id === l.game_id) : undefined;
  const mine = l && t ? seat(t, l.seat) : undefined;
  // One body for every dead link, as on the box: no oracle for which kind of dead.
  if (!l || !t || !mine) return json({ detail: "This seat link is not live." }, 401);
  if (path === "/api/rpg-seat/stream") return json({ detail: "No stream in dev:mock." }, 404);
  if (path === "/api/rpg-seat" && method === "GET") {
    const st = t.game.state;
    const after = url.searchParams.get("after");
    const from = after === null ? 0 : Number(after) + 1;
    const gm = st.seats.find((s) => s.seat === "gm");
    // The box's shape: the GM by its table name, then every filled crew seat, this one too.
    return json({
      game: { id: t.game.id, title: t.game.title, status: t.game.status, kind: t.game.kind },
      seat: l.seat,
      you: { ...mine, portrait_url: null },
      table: [
        ...(gm
          ? [
              {
                seat: "gm",
                kind: "persona",
                name: PERSONAS.find((p) => p.name === gm.persona)?.label ?? "GM",
                playbook: null,
                portrait_url: null,
              },
            ]
          : []),
        ...st.seats
          .filter((s) => s.seat !== "gm" && s.kind !== "empty")
          .map((s) => ({
            seat: s.seat,
            kind: s.kind,
            name: s.sheet?.name ?? s.seat,
            playbook: s.sheet?.playbook ?? null,
            portrait_url: null,
          })),
      ],
      scene: st.scene,
      spotlight: st.spotlight,
      clocks: st.clocks,
      ship: st.ship,
      queued: st.queued,
      pending: st.pending?.seat === l.seat ? st.pending : null,
      transcript: t.transcript.slice(from),
      offset: from,
      turns_left: Math.max(0, l.turn_budget - l.turns_used),
    });
  }
  const act = path.match(/^\/api\/rpg-seat\/(move|choose|pick|help)$/);
  if (!act || method !== "POST") return json({ detail: "Not found." }, 404);
  const p = t.game.state.pending;
  if (!p || p.seat !== l.seat) return json({ detail: "It is not this seat's turn." }, 409);
  const turn = act[1] === "move";
  if (turn) {
    if (l.turns_used >= l.turn_budget) {
      return json({ detail: "This seat has used all its turns." }, 429);
    }
    // Counted as the box counts it, at the claim, and given back if the table refuses it.
    l.turns_used += 1;
  }
  const rest = { move: "move", choose: "roll/choose", pick: "roll/pick", help: "help" }[
    act[1] as "move" | "choose" | "pick" | "help"
  ];
  const answer = decide(t, rest, body(init), json);
  if (turn && !answer.ok) l.turns_used -= 1;
  return answer;
}
