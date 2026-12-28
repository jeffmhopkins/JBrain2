// The bot pack's pure rules (docs/plans/MINECRAFT_BOT_PLAN.md §B0): what a `jb:bot`
// message may say, when a walk has ended, and what an observation holds. No game API
// here, so jbrain-sim tests every rule without a server.

export const OPS = new Set(["spawn", "despawn", "go_to", "observe"]);
export const BOT_NAME = "JB-Bot";
// The wrapper issues ids itself (B1); here they only have to be safe to echo back.
const ID = /^[A-Za-z0-9_-]{1,40}$/;
// Bedrock's world border and build height: a target outside them is a typo or worse.
const XZ_MAX = 30_000_000;
const Y_MIN = -64;
const Y_MAX = 320;
// B0 question 6 measures how long a script line BDS prints before cutting it; until
// then the observation stays well under any likely limit.
export const OBS_MAX = 1000;
// A walk ends as arrived within this many blocks, stuck when it gained less than
// STUCK_MOVE over STUCK_TICKS, and timeout after GO_TO_TICKS (20 ticks a second).
export const ARRIVE_BLOCKS = 2;
export const STUCK_TICKS = 100;
export const STUCK_MOVE = 0.5;
export const GO_TO_TICKS = 1200;
export const CHECK_TICKS = 10;

// Line breaks would split one console line into two, and the second would read as a
// line the wrapper never got from this pack; other control characters are dropped too,
// and so are the Unicode breaks (NEL, line and paragraph separators) a reader may split on.
export const clean = (text) =>
  String(text).replace(/[\u0000-\u001f\u007f\u0085\u2028\u2029]/g, " ");

const cleanAll = (value) => {
  if (typeof value === "string") return clean(value);
  if (Array.isArray(value)) return value.map(cleanAll);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [clean(k), cleanAll(v)]));
  }
  return value;
};

/** The one log line this pack writes, as the object `emit` stringifies. */
export const botLine = (id, status, fields = {}) =>
  cleanAll({ ev: "bot", id: id ?? null, status, ...fields });

/** Only the server console drives the bot: a command block, an NPC or an operator's
 * `/scriptevent` would go around the backend's caps. */
export const fromServer = (ev, sources) => ev.sourceType === sources.Server;

const point = (raw, what) => {
  if (!raw || typeof raw !== "object") throw new Error(`${what} needs x, y and z`);
  const out = {};
  for (const k of ["x", "y", "z"]) {
    const v = raw[k];
    if (typeof v !== "number" || !Number.isFinite(v)) throw new Error(`${what}.${k} isn't a number`);
    out[k] = v;
  }
  if (Math.abs(out.x) > XZ_MAX || Math.abs(out.z) > XZ_MAX) throw new Error(`${what} is past the world border`);
  if (out.y < Y_MIN || out.y > Y_MAX) throw new Error(`${what} is outside the build height`);
  return out;
};

/** `{op, id, ...}` from the console. Throws with the reason; `idOf` recovers the id of a
 * message refused for another reason, so the refusal still answers the right request. */
export const parseBot = (message) => {
  let raw;
  try {
    raw = JSON.parse(message);
  } catch {
    throw new Error("not JSON");
  }
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new Error("not an object");
  if (typeof raw.id !== "string" || !ID.test(raw.id)) throw new Error("bad id");
  if (!OPS.has(raw.op)) throw new Error("unknown op");
  const out = { op: raw.op, id: raw.id };
  if (raw.op === "go_to") out.to = point(raw.to, "to");
  if (raw.op === "spawn" && raw.at !== undefined) out.at = point(raw.at, "at");
  return out;
};

export const idOf = (message) => {
  try {
    const raw = JSON.parse(message);
    return typeof raw?.id === "string" && ID.test(raw.id) ? raw.id : null;
  } catch {
    return null;
  }
};

const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z);

/** A walk's state at its start. */
export const walkStart = (to, from, tick) => ({ to, start: tick, mark: tick, best: dist(from, to) });

/** One check of a walk: { walk, outcome } where outcome is null while it goes on. */
export const walkStep = (walk, pos, tick) => {
  const d = dist(pos, walk.to);
  if (d <= ARRIVE_BLOCKS) return { walk, outcome: "arrived" };
  if (tick - walk.start >= GO_TO_TICKS) return { walk, outcome: "timeout" };
  if (walk.best - d >= STUCK_MOVE) return { walk: { ...walk, best: d, mark: tick }, outcome: null };
  if (tick - walk.mark >= STUCK_TICKS) return { walk, outcome: "stuck" };
  return { walk, outcome: null };
};

const round = (v) => Math.round(v * 10) / 10;
const short = (id) => String(id).replace(/^minecraft:/, "");

/** The observation: one capped line of plain text, never player-written text in B0. */
export const observation = ({ pos, dim, health, maxHealth, items }) => {
  const counts = new Map();
  for (const it of items) counts.set(short(it.typeId), (counts.get(short(it.typeId)) ?? 0) + it.amount);
  const inv = [...counts].map(([k, n]) => `${k} x${n}`).join(", ") || "empty";
  const text =
    `pos ${round(pos.x)} ${round(pos.y)} ${round(pos.z)} ${short(dim)}; ` +
    `health ${round(health)}/${round(maxHealth)}; inventory: ${inv}`;
  const flat = clean(text);
  return flat.length > OBS_MAX ? `${flat.slice(0, OBS_MAX - 3)}...` : flat;
};
