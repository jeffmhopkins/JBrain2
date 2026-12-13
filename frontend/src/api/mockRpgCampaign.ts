// dev:mock fixtures for the RPG's roster, intake and campaigns (SCIFI_RPG_PLAN.md §11, A's and
// D's routes), in the shapes those routes return. Kestrel Reach is the one setting; "The
// Magpie's debt" is a mid-stage campaign with downtime open, "Dust and debts" an early one.

import type {
  RpgBuild,
  RpgCampaign,
  RpgCharacter,
  RpgDowntimeIn,
  RpgNewGame,
  RpgSetting,
  RpgSheet,
  RpgThread,
} from "./client";

type Json = (body: unknown, status?: number) => Response;

const AT = "2026-12-08T19:00:00Z";
const ACTIONS = [
  "scan",
  "hack",
  "patch",
  "fix",
  "fly",
  "sneak",
  "fight",
  "wreck",
  "sense",
  "lead",
  "bargain",
  "charm",
];
const ATTRS: Record<string, string[]> = {
  insight: ["scan", "hack", "patch", "fix"],
  prowess: ["fly", "sneak", "fight", "wreck"],
  resolve: ["sense", "lead", "bargain", "charm"],
};

const SETTING: RpgSetting = {
  id: "kestrel_reach",
  name: "Kestrel Reach",
  premise:
    "A dust belt at the edge of settled space, full of dead ships and people who left somewhere else in a hurry. The crew fly the Magpie, a patched salvage hauler, and owe more on her than she is worth.",
  private: false,
  credit: "Based on Blades in the Dark (CC BY 3.0).",
  ship: { name: "The Magpie", systems: { drive: 2, comms: 1, weapons: 1 } },
  playbooks: [
    {
      name: "Pilot",
      blurb: "Flies anything with an engine.",
      abilities: ["Steady hands", "Slipstream", "Ace of the lanes"],
    },
    {
      name: "Mechanic",
      blurb: "Keeps the Magpie flying.",
      abilities: ["Junkyard genius", "Overclock", "Spare parts"],
    },
    {
      name: "Medic",
      blurb: "Patches bodies and minds.",
      abilities: ["Field surgeon", "Bedside manner", "Combat stims"],
    },
    {
      name: "Face",
      blurb: "Talks the crew into jobs and out of trouble.",
      abilities: ["Silver tongue", "Old friends", "Read the room"],
    },
    {
      name: "Muscle",
      blurb: "Stands between the crew and the airlock.",
      abilities: ["Hard to kill", "Breach and clear", "Intimidating"],
    },
    {
      name: "Hacker",
      blurb: "Talks to machines.",
      abilities: ["Ghost in the wire", "Backdoor", "Signal thief"],
    },
  ],
  factions: [
    { name: "Corvex Combine", about: "A shipping corporation turning the belt into a toll road." },
    { name: "Lantern Synod", about: "Collectors of old-world relics." },
    { name: "Halvard Dock Unions", about: "Run the only station that fixes the Magpie on credit." },
  ],
  places: [{ name: "Halvard Station", about: "A ring of docks and debts." }],
  starters: [
    {
      id: "lantern_job",
      title: "The Lantern job",
      pitch: "A dead Synod barge, a vault, and a Corvex patrol on the way.",
    },
    {
      id: "cold_iron",
      title: "Cold iron run",
      pitch: "Haul an unmarked crate to Halvard before anyone asks what is in it.",
    },
  ],
  plots: [
    {
      id: "synod_ledger",
      kind: "mid",
      title: "The Synod's ledger",
      pitch: "The Synod wants a ledger back, and the Combine wants it burned.",
      sessions: 2,
    },
    {
      id: "last_lane",
      kind: "end",
      title: "The last lane",
      pitch: "Corvex closes the belt. The Magpie runs it or sells out.",
      sessions: 4,
    },
  ],
};

function sheet(
  name: string,
  playbook: string,
  dots: Record<string, number>,
  over: Partial<RpgSheet> = {},
) {
  return {
    name,
    playbook,
    actions: Object.fromEntries(ACTIONS.map((a) => [a, dots[a] ?? 0])),
    stress: 0,
    trauma: [],
    harm: { "1": [], "2": [], "3": [] },
    xp: { insight: 0, prowess: 0, resolve: 0, playbook: 0 },
    abilities: [],
    dead: false,
    setting: "kestrel_reach",
    ...over,
  };
}

function character(
  id: number,
  s: ReturnType<typeof sheet>,
  story: Record<string, string>,
): RpgCharacter {
  return {
    id,
    name: s.name,
    setting: "kestrel_reach",
    sheet: s,
    story,
    portrait_url: null,
    updated_at: AT,
  };
}

interface Camp {
  summary: RpgCampaign;
  ids: number[];
  used: Record<string, number>;
}

let chars: RpgCharacter[] = [];
let camps: Camp[] = [];
let intakes: Map<number, { turns: number; proposal: RpgBuild | null }> = new Map();
let nextChar = 10;
let nextCamp = 10;
let nextIntake = 1;
let seeded = false;

function thread(
  id: number,
  name: string,
  segments: number,
  filled: number,
  status: RpgThread["status"],
): RpgThread {
  return { id, name, pitch: "", clock: { name, segments, filled }, status, visibility: "table" };
}

function camp(
  id: number,
  title: string,
  stage: RpgCampaign["stage"],
  ids: number[],
  open: boolean,
): Camp {
  return {
    ids,
    used: {},
    summary: {
      id,
      title,
      setting: "kestrel_reach",
      setting_name: "Kestrel Reach",
      stage,
      kinds:
        stage === "early"
          ? ["starter", "one_off"]
          : stage === "mid"
            ? ["mid", "one_off"]
            : ["end", "one_off"],
      characters: [],
      threads:
        stage === "mid"
          ? [
              thread(7, "The Synod's ledger", 8, 3, "open"),
              thread(8, "Corvex wants the Magpie", 6, 4, "open"),
              thread(9, "A buyer on Halvard", 6, 0, "proposed"),
            ]
          : [],
      arc: { thread_note_id: null },
      ship: {
        name: "The Magpie",
        hull: { name: "Hull", segments: 6, filled: 1 },
        systems: { drive: 2, comms: 1, weapons: 1 },
        credits: 14,
        heat: 2,
      },
      factions: { corvex_combine: -1, lantern_synod: 1, halvard_dock_unions: 0 },
      downtime_open: open,
      projects: {},
      healing: {},
      assets: [],
      plots: [],
    },
  };
}

function seed(): void {
  if (seeded) return;
  seeded = true;
  chars = [
    character(
      1,
      sheet(
        "Rook",
        "Pilot",
        { fly: 2, sneak: 1, scan: 1, fight: 1, charm: 1, sense: 1 },
        { stress: 2, abilities: ["Slipstream"] },
      ),
      {
        look: "Flight jacket two sizes too big.",
        drive: "Never be grounded again.",
        flaw: "Can't say no to a dare.",
        voice: "Fast, cocky, swears at the ship.",
      },
    ),
    character(
      2,
      sheet(
        "Dave",
        "Mechanic",
        { fix: 2, patch: 1, wreck: 1, scan: 1, lead: 1, sense: 1 },
        { stress: 5, abilities: ["Junkyard genius"] },
      ),
      {
        drive: "Keep the Magpie flying.",
        flaw: "Trusts nothing blinking.",
      },
    ),
    character(
      3,
      sheet(
        "Sable",
        "Face",
        { bargain: 2, charm: 2, sense: 1, sneak: 1, hack: 1 },
        { stress: 1, abilities: ["Silver tongue"] },
      ),
      {
        drive: "Get everyone paid.",
        flaw: "Lies when the truth would do.",
      },
    ),
    character(
      4,
      sheet(
        "Vex",
        "Pilot",
        { fly: 2, sneak: 1, fight: 1, scan: 1, sense: 1, lead: 1 },
        { abilities: ["Ace of the lanes"] },
      ),
      {
        history: "Ex-Corvex, and the Combine remembers.",
      },
    ),
  ];
  camps = [
    camp(1, "The Magpie's debt", "mid", [1, 2, 3], true),
    camp(2, "Dust and debts", "early", [4, 2, 3], false),
  ];
}

/** Fresh fixtures, for tests. */
export function resetMockRpgCampaign(): void {
  seeded = false;
  intakes = new Map();
  nextChar = 10;
  nextCamp = 10;
  nextIntake = 1;
}

function view(c: Camp): RpgCampaign {
  const s = c.summary;
  const played = new Set<string>();
  return {
    ...s,
    characters: c.ids
      .map((id) => chars.find((x) => x.id === id))
      .filter((x): x is RpgCharacter => x !== undefined)
      .map((x) => ({
        id: x.id,
        name: x.name,
        playbook: x.sheet.playbook,
        out: x.sheet.dead || x.sheet.trauma.length >= 4,
        downtime_left: s.downtime_open ? 2 - (c.used[String(x.id)] ?? 0) : 0,
      })),
    threads: s.threads.filter((t) => t.visibility === "table"),
    plots: [
      ...(s.kinds.includes("starter")
        ? SETTING.starters.map((h) => ({ ...h, kind: "starter", sessions: 1 }))
        : []),
      ...SETTING.plots.filter((p) => s.kinds.includes(p.kind)),
    ].map((p) => ({ ...p, played: played.has(p.id) })),
  };
}

function body(init: RequestInit | undefined): Record<string, unknown> {
  return JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
}

function attributeOf(action: string): string {
  return Object.entries(ATTRS).find(([, acts]) => acts.includes(action))?.[0] ?? "";
}

/** The creation rules the engine checks: seven dots, none above 2, a real playbook and ability. */
function checkBuild(b: RpgBuild): string | null {
  const book = SETTING.playbooks.find((p) => p.name === b.playbook);
  if (!b.name?.trim()) return "A character needs a name.";
  if (!book) return `There is no playbook called ${b.playbook}.`;
  if (!book.abilities.includes(b.ability)) return `${b.ability} is not a ${b.playbook} ability.`;
  const dots = Object.values(b.actions ?? {});
  if (dots.some((d) => d < 0 || d > 2)) return "A starting action is 0, 1 or 2.";
  if (dots.reduce((a, d) => a + d, 0) !== 7) return "A starting character has seven action dots.";
  return null;
}

function addCharacter(setting: string, b: RpgBuild): RpgCharacter {
  const { look, drive, flaw, voice, history } = b;
  const story = Object.fromEntries(
    Object.entries({ look, drive, flaw, voice, history }).filter(([, v]) => v),
  ) as Record<string, string>;
  const made = character(
    nextChar++,
    sheet(b.name, b.playbook, b.actions, { abilities: [b.ability] }),
    story,
  );
  made.setting = setting;
  chars.push(made);
  return made;
}

const PROPOSAL: RpgBuild = {
  name: "Kit",
  playbook: "Pilot",
  actions: { fly: 2, sneak: 1, scan: 1, fight: 1, charm: 1, sense: 1 },
  ability: "Slipstream",
  look: "Grease on the cuffs, a medal nobody gave her.",
  drive: "Never be grounded again.",
  flaw: "Can't say no to a dare.",
  voice: "Fast and cocky.",
};

// A painted or edited preview: a flat 1 px SVG stands in for the box's WebP, enough for the
// phone to show and keep it.
function mockPortrait(): Response {
  const hue = Math.floor(Math.random() * 360);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><rect width="1" height="1" fill="hsl(${hue} 40% 40%)"/></svg>`;
  return new Response(svg, { headers: { "Content-Type": "image/svg+xml" } });
}

export function rpgCampaignRoute(
  path: string,
  method: string,
  init: RequestInit | undefined,
  json: Json,
): Response | null {
  seed();
  if (path === "/api/rpg/settings" && method === "GET") return json([SETTING]);

  if (path === "/api/rpg/characters" && method === "GET") return json(chars);
  if (path === "/api/rpg/characters" && method === "POST") {
    const b = body(init) as unknown as RpgBuild & {
      setting: string;
      story: Record<string, string>;
    };
    const refused = checkBuild(b);
    if (refused) return json({ detail: refused }, 422);
    return json(addCharacter(b.setting, { ...b, ...b.story }), 201);
  }
  if (path === "/api/rpg/characters/import" && method === "POST") {
    const file = body(init) as { format?: string; character?: RpgCharacter };
    if (file.format !== "jbrain.rpg.character" || !file.character) {
      return json({ detail: "That isn't a character exported from JBrain." }, 422);
    }
    const made: RpgCharacter = {
      ...file.character,
      id: nextChar++,
      portrait_url: null,
      updated_at: new Date().toISOString(),
    };
    chars.push(made);
    return json(made, 201);
  }
  const out = path.match(/^\/api\/rpg\/characters\/(\d+)\/(export|export\.md)$/);
  if (out && method === "GET") {
    const found = chars.find((c) => c.id === Number(out[1]));
    if (!found) return json({ detail: "no such character" }, 404);
    const stem = `${found.name.toLowerCase().replace(/[^a-z0-9]+/g, "-")}-${found.ruleset ?? "fitd"}`;
    if (out[2] === "export") {
      return new Response(
        JSON.stringify({
          format: "jbrain.rpg.character",
          version: 1,
          character: { ...found, portrait_webp: null },
        }),
        {
          headers: {
            "Content-Type": "application/json",
            "Content-Disposition": `attachment; filename="${stem}.json"`,
          },
        },
      );
    }
    return new Response(`# ${found.name}\n`, {
      headers: {
        "Content-Type": "text/markdown; charset=utf-8",
        "Content-Disposition": `attachment; filename="${stem}.md"`,
      },
    });
  }
  const paint = path.match(/^\/api\/rpg\/characters\/(\d+)\/portrait\/paint$/);
  if (paint && method === "POST") {
    const found = chars.find((c) => c.id === Number(paint[1]));
    if (!found) return json({ detail: "There is no such character." }, 404);
    return mockPortrait();
  }
  const edit = path.match(/^\/api\/rpg\/characters\/(\d+)\/portrait\/edit$/);
  if (edit && method === "POST") {
    if (!chars.some((c) => c.id === Number(edit[1])))
      return json({ detail: "There is no such character." }, 404);
    return mockPortrait();
  }
  const ch = path.match(/^\/api\/rpg\/characters\/(\d+)(?:\/(portrait|advance))?$/);
  if (ch) {
    const found = chars.find((c) => c.id === Number(ch[1]));
    if (!found) return json({ detail: "There is no such character." }, 404);
    if (ch[2] === "portrait" && method === "PUT") {
      const file = (init?.body as FormData | undefined)?.get?.("file");
      found.portrait_url =
        file instanceof Blob && typeof URL.createObjectURL === "function"
          ? URL.createObjectURL(file)
          : `/mock/portrait/${found.id}`;
      return json({ portrait_url: found.portrait_url });
    }
    if (ch[2] === "advance") {
      const pick = body(init) as { action?: string; ability?: string };
      if (pick.action) {
        const track = attributeOf(pick.action);
        if ((found.sheet.xp[track] ?? 0) < 6)
          return json({ detail: `The ${track} track is not full.` }, 422);
        found.sheet.actions[pick.action] = Math.min(3, (found.sheet.actions[pick.action] ?? 0) + 1);
        found.sheet.xp[track] = 0;
      } else if (pick.ability) {
        if ((found.sheet.xp.playbook ?? 0) < 8)
          return json({ detail: "The playbook track is not full." }, 422);
        found.sheet.abilities.push(pick.ability);
        found.sheet.xp.playbook = 0;
      }
      return json(found.sheet);
    }
    if (method === "GET") return json(found);
    if (method === "PUT") {
      const edit = body(init) as { sheet?: Partial<RpgBuild>; story?: Record<string, string> };
      if (edit.sheet?.name) {
        found.name = edit.sheet.name;
        found.sheet.name = edit.sheet.name;
      }
      for (const [k, v] of Object.entries(edit.story ?? {})) {
        if (v) found.story[k] = v;
        else delete found.story[k];
      }
      return json(found);
    }
    if (method === "DELETE") {
      chars = chars.filter((c) => c !== found);
      return new Response(null, { status: 204 });
    }
  }

  if (path === "/api/rpg/intake" && method === "POST") {
    const id = nextIntake++;
    intakes.set(id, { turns: 1, proposal: null });
    return json({
      intake_id: id,
      reply: "Good start. When it goes wrong, does she talk her way out or fly her way out?",
      proposal: null,
    });
  }
  const it = path.match(/^\/api\/rpg\/intake\/(\d+)$/);
  if (it && method === "POST") {
    const id = Number(it[1]);
    const intake = intakes.get(id);
    if (!intake) return json({ detail: "no such intake" }, 404);
    const sent = body(init) as { text?: string; accept?: boolean; edits?: Partial<RpgBuild> };
    if (sent.accept) {
      if (!intake.proposal) return json({ detail: "There is nothing to accept yet." }, 409);
      const build = { ...intake.proposal, ...sent.edits } as RpgBuild;
      const refused = checkBuild(build);
      if (refused) return json({ detail: refused }, 422);
      intakes.delete(id);
      return json(addCharacter(SETTING.id, build), 201);
    }
    intake.turns += 1;
    intake.proposal = { ...PROPOSAL };
    return json({
      intake_id: id,
      reply: "Then she's a pilot. Here's who I think she is; change anything you like.",
      proposal: intake.proposal,
    });
  }

  if (path === "/api/rpg/campaigns" && method === "GET") {
    return json(
      camps.map((c) => ({
        id: c.summary.id,
        title: c.summary.title,
        setting: c.summary.setting,
        stage: c.summary.stage,
        characters: c.ids.length,
        archived: c.summary.archived ?? false,
        ruleset: c.summary.ruleset ?? "fitd",
      })),
    );
  }
  if (path === "/api/rpg/campaigns" && method === "POST") {
    const sent = body(init) as { setting: string; title: string };
    if (!sent.title?.trim()) return json({ detail: "A campaign needs a title." }, 422);
    const made = camp(nextCamp++, sent.title.trim(), "early", [], false);
    camps.push(made);
    return json(view(made), 201);
  }
  const cm = path.match(/^\/api\/rpg\/campaigns\/(\d+)(?:\/(.+))?$/);
  if (!cm) return null;
  const c = camps.find((x) => x.summary.id === Number(cm[1]));
  if (!c) return json({ detail: "There is no such campaign." }, 404);
  const rest = cm[2] ?? "";
  if (rest === "" && method === "GET") return json(view(c));
  if (rest === "" && method === "PATCH") {
    const edit = body(init) as { title?: string; archived?: boolean };
    if (edit.title !== undefined) {
      if (!edit.title.trim()) return json({ detail: "A campaign needs a title." }, 422);
      c.summary.title = edit.title.trim();
    }
    if (edit.archived !== undefined) c.summary.archived = edit.archived;
    return json(view(c));
  }
  if (rest === "" && method === "DELETE") {
    if (busyCampaign(c.summary.id))
      return json({ detail: "A game in this campaign is still being played." }, 409);
    camps = camps.filter((x) => x !== c);
    return new Response(null, { status: 204 });
  }
  if (rest === "enrol") {
    const id = Number(body(init).character_id);
    const who = chars.find((x) => x.id === id);
    if (!who) return json({ detail: "There is no such character." }, 404);
    if (who.setting !== c.summary.setting)
      return json({ detail: `${who.name} was made for another setting.` }, 422);
    if (!c.ids.includes(id)) c.ids.push(id);
    return new Response(null, { status: 204 });
  }
  if (rest === "stage") {
    const sent = body(init) as { stage: RpgCampaign["stage"]; arc?: number };
    const order = ["early", "mid", "end"];
    if (order.indexOf(sent.stage) !== order.indexOf(c.summary.stage) + 1) {
      return json({ detail: "A campaign moves one stage forward at a time." }, 422);
    }
    if (sent.stage === "end" && !sent.arc)
      return json({ detail: "The end stage needs an arc." }, 422);
    const next = camp(c.summary.id, c.summary.title, sent.stage, c.ids, c.summary.downtime_open);
    c.summary = {
      ...next.summary,
      threads: c.summary.threads,
      arc: { thread_note_id: sent.arc ?? null },
    };
    return new Response(null, { status: 204 });
  }
  const th = rest.match(/^threads\/(\d+)\/choose$/);
  if (th) {
    const t = c.summary.threads.find((x) => x.id === Number(th[1]));
    if (!t) return json({ detail: "There is no such thread." }, 404);
    t.status = "open";
    return new Response(null, { status: 204 });
  }
  if (rest === "recap") {
    return json({
      id: c.summary.id,
      title: c.summary.title,
      setting_name: c.summary.setting_name,
      stage: c.summary.stage,
      story: [
        {
          game_id: 1,
          title: "The Lantern job",
          kind: "starter",
          text: "The crew cracked the Lantern's vault and ran the Corvex blockade on a burning drive.",
        },
      ],
      games: [{ id: 1, kind: "starter", title: "The Lantern job", status: "done", sessions: 1 }],
      threads: c.summary.threads,
      crew: view(c).characters.map((x) => ({
        id: x.id,
        name: x.name,
        playbook: x.playbook,
        trauma: [],
        abilities: [],
        dead: false,
      })),
    });
  }
  if (rest === "downtime") {
    const act = body(init) as unknown as RpgDowntimeIn;
    if (!c.summary.downtime_open) return json({ detail: "Downtime opens when a game ends." }, 409);
    const used = c.used[String(act.character_id)] ?? 0;
    if (used >= 2) return json({ detail: "Each character takes 2 actions a gap." }, 409);
    const who = chars.find((x) => x.id === act.character_id);
    if (!who || !c.ids.includes(who.id))
      return json({ detail: "That character is not in this campaign." }, 404);
    c.used[String(act.character_id)] = used + 1;
    const dice = [4, 2];
    let extra: Record<string, unknown> = { dice, kept: 4, outcome: "partial" };
    if (act.action === "vice") {
      const cleared = Math.min(who.sheet.stress, 4);
      who.sheet.stress -= cleared;
      extra = { ...extra, cleared, overindulged: false };
    } else if (act.action === "train") {
      const track = act.track ?? "prowess";
      who.sheet.xp[track] = (who.sheet.xp[track] ?? 0) + 1;
      extra = { track, xp: who.sheet.xp[track], advance_ready: false };
    } else if (act.action === "acquire") {
      if (!act.asset) return json({ detail: "Name the asset to acquire." }, 422);
      const ship = c.summary.ship;
      if (ship) ship.credits -= act.cost ?? 0;
      c.summary.assets.push({ name: act.asset, by: who.name, cost: act.cost ?? 0 });
      extra = { asset: act.asset, cost: act.cost, credits: ship?.credits };
    } else if (act.action === "project") {
      if (!act.project) return json({ detail: "Name the project." }, 422);
      const clock = c.summary.projects[act.project] ?? {
        name: act.project,
        segments: act.segments ?? 8,
        filled: 0,
      };
      clock.filled = Math.min(clock.segments, clock.filled + 1);
      c.summary.projects[act.project] = clock;
      extra = { ...extra, project: act.project, ticked: 1, clock };
    } else if (act.action === "reduce_heat") {
      const ship = c.summary.ship;
      if (ship) ship.heat = Math.max(0, ship.heat - 1);
      extra = { ...extra, heat_cut: 1, heat: ship?.heat };
    } else {
      const clock = c.summary.healing[String(who.id)] ?? {
        name: "Healing",
        segments: 4,
        filled: 0,
      };
      clock.filled = Math.min(4, clock.filled + 1);
      c.summary.healing[String(who.id)] = clock;
      extra = { ...extra, ticked: 1, healed: false, harm: who.sheet.harm };
    }
    return json({
      t: "downtime",
      character_id: who.id,
      action: act.action,
      ...extra,
      left: 1 - used,
      sheet: who.sheet,
    });
  }
  if (rest === "games" && method === "POST") {
    const g = body(init) as unknown as RpgNewGame;
    if (!c.summary.kinds.includes(g.kind))
      return json({ detail: `A ${c.summary.stage} campaign does not play ${g.kind} games.` }, 422);
    if (g.seats.filter((s) => s.kind !== "empty").length < 2)
      return json({ detail: "A game needs at least two filled crew seats." }, 422);
    return json({ game_id: newGame(c, g) }, 201);
  }
  return json({ detail: "Not found." }, 404);
}

type GameMaker = (c: Camp, g: RpgNewGame) => number;
let newGame: GameMaker = () => 1;
let busyCampaign: (campaignId: number) => boolean = () => false;

/** Whether a campaign has a game not yet done, from the games module. */
export function setMockCampaignBusy(busy: (campaignId: number) => boolean): void {
  busyCampaign = busy;
}

/** The games module registers how a campaign's new game becomes a table it serves. */
export function setMockGameMaker(
  make: (campaignId: number, title: string, g: RpgNewGame, roster: RpgCharacter[]) => number,
): void {
  newGame = (c, g) => {
    const plot = view(c).plots.find((p) => p.id === g.plot);
    return make(c.summary.id, g.title ?? plot?.title ?? "A new job", g, chars);
  };
}
