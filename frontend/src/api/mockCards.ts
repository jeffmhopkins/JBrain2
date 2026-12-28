// `npm run dev:mock` fixtures for Card values (docs/plans/CARD_VALUES_PLAN.md W3): one stack
// from the Dec 21 cards with the 054/064 Mewtwo still asked about, one stack still scanning
// that lands after a few polls, and one whose scan failed. A clip or photos sent in mock dev
// scan the same way. `?cards=empty` opens with no stacks. Kept out of mock.ts, which is long
// enough; `mockCards` answers a /api/cards path or returns null.

import type { CardMatch, CardStack, StackCard, TraceStep } from "./client";

const TYPE_COLOR: Record<string, string> = {
  Water: "#3d7cc9",
  Psychic: "#a85fc4",
  Fire: "#e0703c",
  Dragon: "#9aa53c",
  Lightning: "#e3c443",
  Grass: "#5fa55a",
  Colorless: "#9a9a9a",
};

/** A drawn card face for a mock crop: the type's color in a gold frame. */
export function mockCardCropUrl(sha: string): string {
  const color = TYPE_COLOR[sha.split("-")[1] ?? ""] ?? "#888";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 63 88"><rect width="63" height="88" rx="3" fill="#e9c64f"/><rect x="3" y="3" width="57" height="82" rx="2" fill="${color}"/><rect x="7" y="12" width="49" height="34" fill="#f2f2f2" opacity=".85"/><g stroke="#fff" stroke-opacity=".5"><line x1="8" y1="58" x2="55" y2="58"/><line x1="8" y1="64" x2="55" y2="64"/><line x1="8" y1="70" x2="45" y2="70"/></g></svg>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}

function match(
  id: string,
  name: string,
  number: string,
  set: string,
  total: number | null,
  type: string,
  market: number,
): CardMatch {
  return {
    catalog_id: id,
    name,
    number,
    set_name: set,
    set_total: total,
    rarity: "Rare Holo",
    types: [type],
    price: {
      source: "tcgplayer",
      variant: "holofoil",
      currency: "USD",
      market,
      low: null,
      updated: "2026-12-27",
    },
  };
}

const FACTOR: Record<string, number> = { NM: 1, LP: 0.8, MP: 0.6, HP: 0.4 };

let nextId = 1;
let pricesKey = false;

function card(
  m: CardMatch | null,
  over: Partial<StackCard> & { name: string; condition?: StackCard["condition"] },
): StackCard {
  const condition = over.condition ?? "NM";
  const type = m?.types[0] ?? "Colorless";
  const base: StackCard = {
    id: `card-${nextId++}`,
    kind: "pokemon",
    name: over.name,
    number: m ? `${m.number}${m.set_total ? `/${m.set_total}` : ""}` : null,
    set_name: m?.set_name ?? null,
    illustrator: null,
    hp: 120,
    attacks: [],
    rarity: null,
    first_edition: false,
    condition,
    condition_notes: "",
    confidence: 0.9,
    timestamp_ms: null,
    seen: 1,
    has_crop: true,
    crop_sha256: `crop-${type}-${nextId}`,
    source_sha256: `crop-${type}-src${nextId}`,
    fixed: false,
    rereading: false,
    reread_error: null,
    match: m,
    candidates: [],
    question: "",
    rejected: false,
    removed: false,
    value: m?.price ? Math.round(m.price.market * (FACTOR[condition] ?? 1) * 100) / 100 : null,
    currency: m?.price?.currency ?? null,
  };
  return { ...base, ...over, condition };
}

function holiday(): StackCard[] {
  return [
    card(match("base1-6", "Gyarados", "6", "Base Set", 102, "Water", 53.03), {
      name: "Gyarados",
      condition: "HP",
      illustrator: "Mitsuhiro Arita",
      attacks: ["Dragon Rage", "Bubblebeam"],
      condition_notes: "Whitening on every edge, a crease near the corner.",
    }),
    card(
      match(
        "swshp-SWSH223",
        "Mewtwo V",
        "SWSH223",
        "SWSH Black Star Promos",
        null,
        "Psychic",
        8.75,
      ),
      {
        name: "Mewtwo V",
      },
    ),
    // A slab, read off its label and priced at its grade.
    card(
      {
        ...match("sv08.5-161", "Umbreon ex", "161", "Prismatic Evolutions", 131, "Darkness", 1010),
        graded: [
          { company: "PSA", grade: "10", price: 2950, sales: 41, confidence: "high" },
          { company: "PSA", grade: "9", price: 1180, sales: 66, confidence: "high" },
          { company: "CGC", grade: "10", price: 2400, sales: 8, confidence: "medium" },
        ],
        graded_at: new Date().toISOString(),
      },
      {
        name: "Umbreon ex",
        condition: "unknown",
        grade_company: "PSA",
        grade: "10",
        value: 2950,
        currency: "USD",
      },
    ),
    card(null, {
      name: "Mewtwo ex",
      number: "054/128",
      crop_sha256: "crop-Psychic-x",
      candidates: [
        match("30th-064", "Mewtwo ex", "064", "30th Celebration", 128, "Psychic", 3.1),
        match("pr-054", "Mewtwo ex", "054", "Prismatic Evolutions", 131, "Psychic", 2.4),
      ],
      question: "no printing of that name has the number that was read",
    }),
    card(match("me06-084", "Mega Rayquaza ex", "084", "Delta Reign", 103, "Dragon", 4.0), {
      name: "Mega Rayquaza ex",
    }),
    card(match("base4-27", "Mr. Mime", "27", "Base Set 2", 130, "Psychic", 3.74), {
      name: "Mr. Mime",
      condition: "LP",
    }),
    card(match("xy1-42", "Pikachu", "42", "XY", 146, "Lightning", 3.51), {
      name: "Pikachu",
      condition: "LP",
    }),
  ];
}

function step(
  kind: string,
  title: string,
  detail: string | null,
  cards: string[] = [],
  reasoning = "",
  ms = 1200,
): TraceStep {
  return {
    kind,
    title,
    detail,
    cards,
    reasoning,
    state: "done",
    started_at: "2026-12-27T20:10:30Z",
    ms,
  };
}

/** The holiday stack's working, as the box writes it. */
function holidayTrace(): TraceStep[] {
  return [
    step(
      "frames",
      "Pulling the held, sharp frames from the clip",
      "Kept 9 stills of 640 frames: the moments a card was held still and sharp.",
      [],
      "",
      4100,
    ),
    step(
      "read",
      "Reading still 1 of 9",
      "Found 2 cards: Gyarados 6/102, Mewtwo V SWSH223.",
      ["Gyarados 6/102", "Mewtwo V SWSH223"],
      "Two cards side by side. The left one is a Gyarados, Base Set holo, 6/102 at the bottom right, Mitsuhiro Arita credited. Heavy whitening on every edge and a crease near the top corner, so heavily played. The right one is a black star promo, Mewtwo V, SWSH223, clean surface.",
      58200,
    ),
    step(
      "match",
      "Looking up Gyarados 6/102",
      "It's Gyarados, Base Set 6. Worth $21.21 in HP (tcgplayer holofoil market $53.03).",
      ["Gyarados 6/102"],
    ),
    step(
      "match",
      "Looking up Mewtwo V SWSH223",
      "It's Mewtwo V, SWSH Black Star Promos SWSH223. Worth $8.75 in NM (tcgplayer holofoil market $8.75).",
      ["Mewtwo V SWSH223"],
    ),
    step(
      "read",
      "Reading still 2 of 9",
      "Found 1 card: Mewtwo ex 054/128.",
      ["Mewtwo ex 054/128"],
      "A Mewtwo ex, full art. The number is small and catches the light; it could be 054 or 064, and the set total looks like 128. Not sure of the number.",
      61400,
    ),
    step(
      "zoom",
      "Zooming in on Mewtwo ex's number",
      "Kept 054/128: the closer look was no surer.",
      ["Mewtwo ex 054/128"],
      "The strip is blurred across the middle digit. 054 is the likelier read but a 6 is possible.",
      14800,
    ),
    step(
      "match",
      "Looking up Mewtwo ex 054/128",
      "2 printings could fit, so it asks you which. no printing of that name has the number that was read",
      ["Mewtwo ex 054/128"],
    ),
    step("done", "Done: 6 cards, 5 priced, $42.33 in all.", null, [], "", 0),
  ];
}

/** The working so far of a scan `n` polls in: the steps done, then the one it is on. */
function liveTrace(n: number): TraceStep[] {
  const all = holidayTrace().slice(0, -1);
  const shown = all.slice(0, Math.min(n + 1, all.length));
  return shown.map((s, i) =>
    i === shown.length - 1
      ? {
          ...s,
          state: "active",
          detail: null,
          ms: null,
          cards: s.kind === "read" ? [] : s.cards,
          reasoning: s.reasoning.slice(0, Math.max(40, Math.round(s.reasoning.length / 2))),
        }
      : s,
  );
}

function total(cards: StackCard[]): number {
  const sum = cards
    .filter((c) => !c.removed && c.currency === "USD")
    .reduce((n, c) => n + (c.value ?? 0), 0);
  return Math.round(sum * 100) / 100;
}

function finish(s: CardStack): CardStack {
  const kept = s.cards.filter((c) => !c.removed);
  return {
    ...s,
    card_count: kept.length,
    open_questions: kept.filter((c) => !c.match && c.question && !c.rejected).length,
    total_value: total(s.cards),
    cards: [...kept]
      .sort((a, b) => (b.value ?? -1) - (a.value ?? -1))
      .concat(s.cards.filter((c) => c.removed)),
  };
}

function stack(id: string, title: string, over: Partial<CardStack> = {}): CardStack {
  return finish({
    id,
    title,
    source_kind: "video",
    status: "ready",
    error: null,
    frames: 640,
    stills: 9,
    created_at: "2026-12-27T20:10:00Z",
    scanned_at: "2026-12-27T20:12:00Z",
    card_count: 0,
    open_questions: 0,
    total_value: 0,
    share_url: null,
    cards: [],
    ...over,
  });
}

const SCAN_POLLS = 6;
let stacks: CardStack[] | null = null;
const polls = new Map<string, number>();

function seed(): CardStack[] {
  if (new URLSearchParams(globalThis.location?.search ?? "").get("cards") === "empty") return [];
  polls.set("stack-scan", 0);
  return [
    stack("stack-scan", "Binder pages", {
      status: "scanning",
      cards: [],
      scanned_at: null,
      trace: liveTrace(0),
    }),
    stack("stack-dec27", "Holiday stack", { cards: holiday(), trace: holidayTrace() }),
    stack("stack-failed", "Card video", {
      status: "failed",
      error: "ffmpeg could not read the clip",
      created_at: "2026-12-26T18:00:00Z",
      trace: [
        {
          ...step("frames", "Pulling the held, sharp frames from the clip", null),
          state: "failed",
          detail: "ffmpeg could not read the clip",
        },
        {
          ...step("stopped", "The scan stopped", "ffmpeg could not read the clip", [], "", 0),
          state: "failed",
        },
      ],
    }),
  ];
}

function json(body: unknown, status = 200): Response {
  return new Response(body === null ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** A scanning stack shows a step more each poll and lands after six, as the box's job would. */
function tick(s: CardStack): CardStack {
  if (s.status !== "scanning") return s;
  const n = (polls.get(s.id) ?? 0) + 1;
  polls.set(s.id, n);
  if (n < SCAN_POLLS) return { ...s, trace: liveTrace(n) };
  return finish({
    ...s,
    status: "ready",
    cards: holiday(),
    trace: holidayTrace(),
    scanned_at: new Date().toISOString(),
  });
}

function put(next: CardStack): CardStack {
  stacks = (stacks ?? []).map((s) => (s.id === next.id ? next : s));
  return next;
}

// A mock reel renders over a few polls, then plays a stand-in clip.
const reels = new Map<string, number>();

export function mockReelStatus(id: string): Response {
  const polls = (reels.get(id) ?? 0) + 1;
  reels.set(id, polls);
  const done = polls > 3;
  return json({
    video_id: id,
    title: "Card reel",
    status: done ? "ready" : "rendering",
    progress: done ? 1 : polls / 4,
    frames_done: 0,
    frames_total: 0,
    duration_s: done ? 24 : null,
    width: 1080,
    height: 1920,
    fps: 30,
    size_bytes: null,
    source_size_bytes: null,
    quality: "standard",
    recipe: "slideshow",
    error: null,
    audio: null,
  });
}

export function mockCards(url: URL, method: string, init?: RequestInit): Response | null {
  const path = url.pathname;
  const reel = /^\/api\/videos\/(reel-[^/]+)$/.exec(path);
  if (reel?.[1]) return mockReelStatus(reel[1]);
  if (path === "/api/settings/card-prices/test") {
    return json(
      pricesKey
        ? { ok: true, detail: "The key works: graded prices for 3 grades came back." }
        : { ok: false, detail: "No key is set." },
    );
  }
  if (path === "/api/settings/card-prices") {
    if (method === "PUT") pricesKey = !(init?.body as string | undefined)?.includes('"api_key":""');
    return json({ key_present: pricesKey });
  }
  if (!path.startsWith("/api/cards/")) return null;
  stacks ??= seed();
  const body = typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : null;

  if (path === "/api/cards/uploads" && method === "POST") {
    const type = url.searchParams.get("media_type") ?? "video/mp4";
    return json({ sha256: `upload-${nextId++}`, media_type: type, size_bytes: 1 }, 201);
  }
  if (path === "/api/cards/stacks" && method === "GET") {
    stacks = stacks.map(tick);
    return json(stacks);
  }
  if (path === "/api/cards/stacks" && method === "POST") {
    const uploads = (body as { uploads: { media_type: string }[] }).uploads;
    const video = uploads[0]?.media_type.startsWith("video/") ?? true;
    const made = stack(`stack-${nextId++}`, video ? "Card video" : "Card photos", {
      source_kind: video ? "video" : "photos",
      status: "scanning",
      created_at: new Date().toISOString(),
      scanned_at: null,
      trace: liveTrace(0),
    });
    stacks = [made, ...stacks];
    return json(made, 201);
  }
  const m = /^\/api\/cards\/stacks\/([^/]+)(\/.*)?$/.exec(path);
  const found = m ? stacks.find((s) => s.id === m[1]) : undefined;
  if (!m || !found) return json({ detail: "no such stack" }, 404);
  const rest = m[2] ?? "";

  if (rest === "" && method === "GET") return json(put(tick(found)));
  if (rest === "" && method === "PATCH") {
    return json(put({ ...found, title: (body as { title: string }).title }));
  }
  if (rest === "" && method === "DELETE") {
    stacks = stacks.filter((s) => s.id !== found.id);
    return json(null, 204);
  }
  if (rest === "/scan" && method === "POST") {
    if (found.status === "scanning")
      return json({ detail: "that stack is already being scanned" }, 409);
    polls.set(found.id, 0);
    return json(put({ ...found, status: "scanning", error: null, trace: liveTrace(0) }));
  }
  if (rest === "/share" && method === "POST") {
    if (found.status !== "ready") return json({ detail: "the stack is not scanned yet" }, 409);
    return json(
      put({
        ...found,
        share_url: found.share_url ?? `/s/mock${found.id.slice(-6)}/`,
        shared_reel_video_id: found.reel_video_id ?? null,
      }),
    );
  }
  if (rest === "/reel" && method === "POST") {
    if (found.status !== "ready")
      return json({ detail: "Wait for the scan to finish first." }, 409);
    const id = `reel-${nextId++}`;
    reels.set(id, 0);
    return json(put({ ...found, reel_video_id: id }));
  }
  if (rest === "/share" && method === "DELETE") return json(put({ ...found, share_url: null }));
  if (rest === "/add" && method === "POST") {
    if (found.status === "scanning") return json({ detail: "the stack is being scanned" }, 409);
    polls.set(found.id, 0);
    // Added cards land as the holiday stack's first card again, as a stand-in.
    return json(
      put({
        ...found,
        status: "scanning",
        trace: liveTrace(0),
        source_count: (found.source_count ?? 1) + 1,
      }),
    );
  }
  if (rest === "/combine" && method === "POST") {
    const fromId = (body as { from_stack_id: string }).from_stack_id;
    const from = stacks.find((s) => s.id === fromId);
    if (!from || from.id === found.id) return json({ detail: "no such stack" }, 409);
    stacks = stacks.filter((s) => s.id !== fromId);
    return json(
      put(
        finish({
          ...found,
          source_kind: "mixed",
          cards: [...found.cards, ...from.cards],
          share_stale: !!found.share_url,
        }),
      ),
    );
  }

  const rr = /^\/cards\/([^/]+)\/reread$/.exec(rest);
  if (rr && method === "POST") {
    const target = found.cards.find((x) => x.id === rr[1]);
    if (!target || target.rereading) return json({ detail: "already being read" }, 409);
    const busy = { ...target, rereading: true, reread_error: null };
    put({ ...found, cards: found.cards.map((x) => (x.id === busy.id ? busy : x)) });
    // Done on the next read of the stack, as the box's job would be a minute later.
    setTimeout(() => {
      const now = stacks?.find((x) => x.id === found.id);
      if (!now) return;
      put({
        ...now,
        cards: now.cards.map((x) => (x.id === busy.id ? { ...x, rereading: false } : x)),
      });
    }, 2500);
    return json(busy);
  }
  const c = /^\/cards\/([^/]+)$/.exec(rest);
  if (c && method === "DELETE") {
    if (!found.cards.some((x) => x.id === c[1])) return json({ detail: "no such card" }, 409);
    return json(
      put(
        finish({
          ...found,
          cards: found.cards.filter((x) => x.id !== c[1]),
          share_stale: !!found.share_url,
        }),
      ),
    );
  }
  if (c && method === "PATCH") {
    const target = found.cards.find((x) => x.id === c[1]);
    if (!target) return json({ detail: "no such card" }, 404);
    const a = body as {
      catalog_id?: string;
      none_of_these?: boolean;
      condition?: StackCard["condition"];
      removed?: boolean;
      grade_company?: StackCard["grade_company"];
      grade?: string;
      raw?: boolean;
    };
    let next = { ...target };
    if (a.grade_company && a.grade) {
      next.grade_company = a.grade_company;
      next.grade = a.grade;
    }
    if (a.raw) {
      next.grade_company = null;
      next.grade = null;
    }
    if (a.catalog_id) {
      const pool = [...(next.match ? [next.match] : []), ...next.candidates];
      const chosen = pool.find((x) => x.catalog_id === a.catalog_id);
      if (!chosen)
        return json({ detail: "that printing is not one of this card's candidates" }, 422);
      next = {
        ...next,
        match: chosen,
        candidates: pool.filter((x) => x !== chosen),
        question: "",
        rejected: false,
      };
    } else if (a.none_of_these) {
      next = {
        ...next,
        candidates: [...(next.match ? [next.match] : []), ...next.candidates],
        match: null,
        question: "you said it is none of these",
        rejected: true,
      };
    }
    if (a.condition) next.condition = a.condition;
    if (a.removed !== undefined) next.removed = a.removed;
    const price = next.match?.price;
    if (next.grade_company && next.grade) {
      const sold = next.match?.graded?.find(
        (p) => p.company === next.grade_company && p.grade === next.grade,
      );
      next.value = sold?.price ?? null;
      next.currency = sold ? "USD" : null;
    } else {
      next.value = price
        ? Math.round(price.market * (FACTOR[next.condition] ?? 1) * 100) / 100
        : null;
      next.currency = price?.currency ?? null;
    }
    put(finish({ ...found, cards: found.cards.map((x) => (x.id === next.id ? next : x)) }));
    return json(next);
  }
  return json({ detail: "not found" }, 404);
}
