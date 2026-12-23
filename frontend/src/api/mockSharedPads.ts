// dev:mock fixtures for shared pads (docs/mocks/shared-pads/): four pads, House projects with a
// marked block from the web and a three-line top, its history, and the chats that use it. Every
// chat's Shared pads section starts off, as a real chat's does.

import type { ChatSharedPads, SharedPad, SharedPadMode, SharedPadVersion } from "./client";

interface Held {
  pad: SharedPad;
  versions: {
    v: SharedPadVersion;
    body: string;
    marks: { from: number; to: number; at: string }[];
  }[];
}

const MIN = 60_000;
const at = (minsAgo: number) => new Date(Date.now() - minsAgo * MIN).toISOString();

const HOUSE = `# House projects
Roof first, before March rains.
Budget for the year: $22,000.

## Roof
- Ridgeline  $12,900  10-yr warranty
- Carver & Sons  $14,200  25-yr
- Summit  $16,050  25-yr, gutters incl.
Decide by Jan 15.

## Kitchen
- Faucet drips, cartridge ordered
- Cabinet doors: paint, not replace

## Gutters
- Clean in Nov and Apr
Guards: $7 to $12 a foot installed. Mesh beats foam under oaks.
Still clean yearly.
`;

function pad(id: string, name: string, body: string, over: Partial<SharedPad>): SharedPad {
  return {
    id,
    name,
    version: 1,
    size: new TextEncoder().encode(body).length,
    lines: body.split("\n").length - 1,
    top_lines: 0,
    updated_at: at(60 * 24 * 3),
    deleted_at: null,
    task_id: null,
    last_writer: "owner",
    last_kind: "edit",
    chats: 0,
    ...over,
  };
}

function version(n: number, writer: string, title: string, minsAgo: number, note: string) {
  return {
    version: n,
    writer,
    kind: "edit",
    note,
    size: 3100,
    created_at: at(minsAgo),
    marked: n === 16,
    writer_title: title,
  };
}

const pads: Held[] = [
  {
    pad: pad("pad-house", "House projects", HOUSE, {
      version: 16,
      top_lines: 3,
      updated_at: at(2),
      last_writer: "mock-roof",
      last_writer_title: "Roof repair quotes",
      chats: 3,
    }),
    versions: [
      {
        v: version(16, "mock-roof", "Roof repair quotes", 2, "+2 lines"),
        body: HOUSE,
        marks: [{ from: 17, to: 18, at: at(2) }],
      },
      {
        v: version(15, "mock-roof", "Roof repair quotes", 5, "+1 line"),
        body: HOUSE.slice(0, HOUSE.indexOf("Guards")),
        marks: [],
      },
      {
        v: version(14, "mock-kitchen", "Kitchen remodel", 7, "2 lines changed"),
        body: HOUSE.slice(0, HOUSE.indexOf("Guards")).replace(
          "- Summit  $16,050  25-yr, gutters incl.\n",
          "",
        ),
        marks: [],
      },
      {
        v: { ...version(13, "owner", "", 60 * 24, "edited on this page"), writer_title: "" },
        body: "# House projects\nRoof first.\n",
        marks: [],
      },
    ],
  },
  {
    pad: pad("pad-gifts", "Gift ideas", "- Quorra: telescope\n- Tamsin: paints\n", { chats: 2 }),
    versions: [],
  },
  {
    pad: pad("pad-meals", "Meal plan", "Sunday: chili\n", { chats: 1, updated_at: at(60 * 24) }),
    versions: [],
  },
  {
    pad: pad("pad-trip", "Trip to Asheville", "Fall weekend\n", { updated_at: at(60 * 24 * 22) }),
    versions: [],
  },
];
for (const h of pads) {
  if (h.versions.length === 0) {
    h.versions.push({
      v: version(1, "owner", "", 60 * 24 * 3, ""),
      body: "",
      marks: [],
    });
  }
}

const modes = new Map<string, Map<string, SharedPadMode>>();
const switches = new Map<string, boolean>();

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function section(chat: string): ChatSharedPads {
  const held = modes.get(chat) ?? new Map<string, SharedPadMode>();
  return {
    on: switches.get(chat) ?? false,
    pads: pads
      .filter((h) => !h.pad.deleted_at)
      .map(({ pad: p, versions }) => {
        const mode = held.get(p.id) ?? "off";
        const top = (versions[0]?.body ?? "").split("\n").slice(0, p.top_lines).join("\n");
        return {
          id: p.id,
          name: p.name,
          size: p.size,
          top_lines: p.top_lines,
          mode,
          top_chars: mode !== "off" && p.top_lines ? top.length : 0,
        };
      }),
  };
}

function bump(h: Held, body: string, note: string): SharedPad {
  const n = h.pad.version + 1;
  h.versions.unshift({ v: version(n, "owner", "", 0, note), body, marks: [] });
  h.pad = { ...h.pad, version: n, updated_at: at(0), last_writer: "owner", last_writer_title: "" };
  return h.pad;
}

export function mockSharedPads(url: URL, method: string, body: unknown): Response | null {
  const path = url.pathname;
  const chat = path.match(/^\/api\/sessions\/([^/]+)\/shared-pads(?:\/([^/]+))?$/);
  if (chat) {
    const id = chat[1] ?? "";
    if (method === "PUT" && chat[2]) {
      const m = modes.get(id) ?? new Map<string, SharedPadMode>();
      m.set(chat[2], (body as { mode: SharedPadMode }).mode);
      modes.set(id, m);
    } else if (method === "PUT") {
      switches.set(id, (body as { on: boolean }).on);
    }
    return json(section(id));
  }
  if (path === "/api/shared-pads" && method === "GET") {
    const gone = url.searchParams.get("deleted") === "true";
    const tasks = url.searchParams.get("tasks") === "true";
    return json(
      pads
        .filter((h) => Boolean(h.pad.deleted_at) === gone && Boolean(h.pad.task_id) === tasks)
        .map((h) => h.pad),
    );
  }
  const taskPad = path.match(/^\/api\/tasks\/([^/]+)\/pad$/);
  if (taskPad && method === "GET") {
    const own = pads.find((h) => h.pad.task_id === taskPad[1]);
    return json({ on: Boolean(own), pad: own?.pad ?? null });
  }
  if (path === "/api/shared-pads" && method === "POST") {
    const name = (body as { name: string }).name;
    const h: Held = {
      pad: pad(`pad-${pads.length + 1}`, name, "", { updated_at: at(0) }),
      versions: [{ v: version(1, "owner", "", 0, ""), body: "", marks: [] }],
    };
    pads.push(h);
    return json(h.pad, 201);
  }
  const one = path.match(/^\/api\/shared-pads\/([^/]+)(?:\/([a-z-]+))?$/);
  const h = one ? pads.find((x) => x.pad.id === one[1]) : undefined;
  if (!one || !h) return one ? json({ detail: "no such pad" }, 404) : null;
  const rest = one[2] ?? "";
  if (rest === "" && method === "GET" && url.searchParams.has("diff")) {
    const v = Number(url.searchParams.get("version"));
    const content = `--- version ${v - 1}\n+++ version ${v}\n@@ -1,2 +1,2 @@\n ## Kitchen\n-Faucet drips\n+- Faucet drips, cartridge ordered\n`;
    return json({ id: h.pad.id, version: v, content, diff_from: v - 1, marks: [] });
  }
  if (rest === "" && method === "GET") {
    const now = h.versions[0];
    return json({
      id: h.pad.id,
      version: h.pad.version,
      content: now?.body ?? "",
      marks: now?.marks ?? [],
    });
  }
  if (rest === "" && method === "PUT") return json(bump(h, (body as { body: string }).body, ""));
  if (rest === "" && method === "PATCH") {
    h.pad = { ...h.pad, ...(body as Partial<SharedPad>) };
    return json(h.pad);
  }
  if (rest === "" && method === "DELETE") {
    h.pad = { ...h.pad, deleted_at: at(0) };
    return json(h.pad);
  }
  if (rest === "versions") return json(h.versions.map((x) => x.v));
  if (rest === "chats") {
    return json([
      { id: "mock-roof", title: "Roof repair quotes", mode: "edit", on: true },
      { id: "mock-kitchen", title: "Kitchen remodel", mode: "edit", on: true },
      { id: "mock-spring", title: "Spring planting", mode: "read", on: false },
    ]);
  }
  const keep = h.versions[0]?.body ?? "";
  if (rest === "restore" || rest === "undo" || rest === "clear-mark")
    return json(bump(h, keep, rest));
  if (rest === "undelete") {
    h.pad = { ...h.pad, deleted_at: null };
    return json(h.pad);
  }
  return null;
}
