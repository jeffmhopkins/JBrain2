// The bot pack's pure rules (docs/plans/MINECRAFT_BOT_PLAN.md §B0, §B1a, §B1b, §B1c): what a
// `jb:bot` message may say, how a walk is planned and when it ends, which blocks the bot may
// take and with what, its recipes, smelting and food, what it may attack, its reflexes, and
// what an observation holds. No
// game API here, so jbrain-sim tests every rule without a server.

export const VERBS = new Set([
  "go_to", "collect", "craft", "place", "say", "eat", "respawn", "smelt", "attack", "follow",
  "strip_mine", "sleep", "deposit", "withdraw", "shear", "mine_to", "leave_mine", "hole_up", "recover",
  "home_wall",
]);
export const OPS = new Set(["spawn", "despawn", "observe", "stop", "protect", "look", "plan", ...VERBS]);
export const BOT_NAME = "JB-Bot";
export const DEPOSIT_ITEMS_MAX = 16;
// sleep: refused with a hostile mob this close (as the game refuses a player); the verb
// waits this long to see the bot lie down, and this long in bed for the night to pass.
export const SLEEP_HOSTILE_NEAR = 8;
export const SLEEP_START_TICKS = 2 * 20;
export const SLEEP_WAIT_TICKS = 10 * 20;
export const CHEST_SLOTS = 27;
// shear: a sheep this close is looked for, sheared from this near, and its wool picked up
// for this long after; the whole verb gives up after SHEAR_TICKS.
export const SHEAR_RANGE = 16;
// How far off a sheep is seen, and looked for by the shear (chased from there): the
// protected window's own reach, where a sheep may still be taken.
export const SHEEP_SIGHT = 40;
// How often a leg out to sheep looks about.
export const SIGHT_TICKS = 20;
// How long a sheep the shear couldn't reach in time is passed over: long enough for the
// rest of the day's look to go elsewhere.
export const SHUN_TICKS = 3 * 60 * 20;
export const SHEAR_REACH = 2.5;
export const SHEAR_PICKUP_TICKS = 3 * 20;
// How long a killed mob's death plays before its drops appear.
export const DEATH_DROP_TICKS = 30;
export const SHEAR_TICKS = 30 * 20;
// A kill for the wool, with no shears: a hit sheep runs, and the chase takes longer.
export const KILL_TICKS = 60 * 20;
// The wool a shear walks over: only what lies this close to where the sheep stood.
export const SHEAR_DROP_REACH = 3;

/** Whether the night passed while the bot was in bed: the clock moved further than the
 * ticks spent there (a skip jumps it to morning), wrapping at a day's 24,000. */
export const nightSkipped = (from, to, ticks) => (to - from + 24_000) % 24_000 > ticks + 40;
// The ticking area that keeps the bot's ground loaded (B0 question 4): one, named for it.
export const AREA_NAME = "jb_bot";
// The area moves by adding the next before removing the last, under the other name: the
// game won't add a name it's removing in the same tick, so a remove-then-add of one name
// left the bot with none (seen on the box, 2026-12-30: no area after a teleport).
export const AREA_NAMES = [AREA_NAME, "jb_bot_b"];
export const AREA_CHUNKS = 4;
// The wrapper issues ids itself; here they only have to be safe to echo back.
const ID = /^[A-Za-z0-9_-]{1,40}$/;
const ITEM = /^(minecraft:)?[a-z0-9_]{1,64}$/;
// A gamertag as Xbox allows it, the wrapper's own pattern for `follow {player}`.
const GAMERTAG = /^[A-Za-z0-9 _]{1,32}$/;
// Bedrock's world border and build height: a target outside them is a typo or worse.
const XZ_MAX = 30_000_000;
const Y_MIN = -64;
const Y_MAX = 320;
export const COUNT_MAX = 64;
// About 1,500 characters (§2); B1a's box check (question 6) measures BDS's real limit.
export const OBS_MAX = 1500;
export const TPS = 20;
// Every running verb is stepped this often.
export const LOOP_TICKS = 5;
// A walk ends as arrived within this many blocks; a hop is stuck when it gained less
// than STUCK_MOVE over STUCK_TICKS.
export const ARRIVE_BLOCKS = 2;
// How far under a go_to's height the ground may slope away and the walk end there instead.
export const SLOPE_DROP = 3;
export const STUCK_TICKS = 100;
export const STUCK_MOVE = 0.5;
// B0 saw navigateToLocation arrive for every target 10 to 20 blocks away and refuse
// every one 25 or more: a long trip is a chain of hops no longer than this.
export const HOP_MAX = 16;
// A trip this long or more is run straight at, hop by hop, before any pathing: the sheep
// and the trees looked for far off (the owner, 2027-01-01: "as fast as possible").
export const STRAIGHT_FROM = 60;
// A hop that fails at this many lengths (each half the last) is stuck.
export const HOP_TRIES = 3;
// The headings tried at each length before it is halved, in degrees off the straight line.
// On the box (2026-12-28) a straight hop into a lake, a cliff or a house failed at every
// length, so a trip needs to bend around what's in the way.
export const DETOUR_TURNS = [0, 45, -45, 90, -90];
// 5 s a block of the straight-line distance, at most 180 s.
export const GO_TO_S_PER_BLOCK = 5;
export const GO_TO_MAX_S = 180;
export const COLLECT_RANGE = 32;
export const COLLECT_MAX_S = 120;
// Close enough to break a block from.
export const REACH = 3;
export const BREAK_MAX_TICKS = 15 * TPS;
// Only drops from blocks the bot broke this recently, near where they fell, are walked to.
export const DROP_TICKS = 30 * TPS;
export const DROP_REACH = 3;
// recover: how far from where it died its drops are looked for (they scatter a block or
// two), and how long the pickup goes without one picked before it gives up on the rest.
export const DEATH_DROP_REACH = 4;
export const RECOVER_PICK_TICKS = 200;
export const PICKUP_TICKS = 3 * TPS;
// A block this close to a protected point is never broken.
export const PROTECT_RADIUS = 8;
export const PROTECT_MAX = 512;
export const PROTECT_CHUNK = 64;
// The backend sends only the points within NEAR_BLOCKS (on x and z) of the spot it sent
// them for. A block farther than WINDOW from that spot could sit next to a point that was
// left out, so collect and place never touch one.
export const NEAR_BLOCKS = 48;
export const WINDOW = NEAR_BLOCKS - PROTECT_RADIUS;
export const TABLE_REACH = 4;
// How far from its bed the bot's own table and furnace count as its home's.
export const STATION_REACH = 8;
export const PLACE_REACH = 3;
export const SAY_MAX = 200;
export const SAY_GAP_TICKS = 10 * TPS;
export const EAT_TICKS = 40;
export const HUNGRY_AT = 6;
export const CREEPER_NEAR = 4;
// A reflex that couldn't start (no food left) waits this long before trying again.
export const REFLEX_QUIET_TICKS = 10 * TPS;
// A block is in reach from where the bot stands when it is at most this far below its
// feet or above them, and has a face open to the air to strike.
export const REACH_BELOW = 2;
export const REACH_ABOVE = 2;
// The nearest blocks of a find that are checked for reach (each costs block reads).
export const CANDIDATES = 16;
export const FLEE_TO = 8;
export const FLEE_MAX_TICKS = 5 * TPS;
// The notable-block scan looks this far around the bot, one kind of block a step.
export const SCAN_RADIUS = 16;
export const SCAN_HEIGHT = 8;
export const MOB_RANGE = 16;
export const PLAYER_RANGE = 32;
// smelt: a furnace this close, and the slots of its container (Bedrock's furnace order).
// A furnace cooks one item every SMELT_S_PER_ITEM, so the deadline grows with the count:
// a flat 120 s could never finish more than 12.
export const SMELT_S_PER_ITEM = 10;
export const SMELT_SLACK_S = 30;
export const SMELT_MAX_S = 11 * 60;
export const FURNACE_INPUT = 0;
export const FURNACE_FUEL = 1;
export const FURNACE_OUTPUT = 2;
// A furnace cooks one item in 10 s: an empty fuel slot and no new output for longer than
// that means the fire went out.
export const SMELT_STALL_TICKS = 15 * TPS;
// attack: the target is the nearest of its type this close, given up past LOST.
export const ATTACK_RANGE = 16;
export const ATTACK_LOST = 24;
export const ATTACK_MAX_S = 30;
export const ATTACK_REACH = 3;
// Under this health the bot stops fighting (the plan's "health under 6").
export const LOW_HEALTH = 6;
// A mob takes a hit at most every 10 ticks (its hurt time), so faster swings are wasted.
export const ATTACK_GAP_TICKS = 10;
// A chase re-plans its path this often: every step would restart the walk each time.
export const RENAV_TICKS = 20;
// The defend reflex: a listed mob this close that hurt the bot this recently is fought
// back at this much health with a weapon, and fled otherwise.
export const DEFEND_NEAR = 3;
export const HURT_TICKS = 2 * TPS;
export const DEFEND_HEALTH = 10;
// follow: kept within FOLLOW_NEAR, for at most FOLLOW_MAX_S; a player farther than
// FOLLOW_LOST (a teleport, a gate) is beyond any path a SimulatedPlayer finds.
export const FOLLOW_NEAR = 3;
export const FOLLOW_MAX_S = 300;
export const FOLLOW_LOST = 64;
// A gamertag is at most 16 characters and a name tag is the player's to choose: kept
// short so one can't fill the observation.
const UNTRUSTED_MAX = 32;

const bare = (id) => String(id ?? "").replace(/^minecraft:/, "");
export const full = (id) => (String(id).includes(":") ? String(id) : `minecraft:${id}`);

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

// ---- messages -------------------------------------------------------------------------

const num = (v, what) => {
  if (typeof v !== "number" || !Number.isFinite(v)) throw new Error(`${what} isn't a number`);
  return v;
};

const point = (raw, what, needY = true) => {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new Error(`${what} needs x and z`);
  const out = { x: num(raw.x, `${what}.x`), z: num(raw.z, `${what}.z`) };
  if (raw.y !== undefined || needY) out.y = num(raw.y, `${what}.y`);
  if (Math.abs(out.x) > XZ_MAX || Math.abs(out.z) > XZ_MAX) throw new Error(`${what} is past the world border`);
  if (out.y !== undefined && (out.y < Y_MIN || out.y > Y_MAX)) throw new Error(`${what} is outside the build height`);
  return out;
};

const itemId = (raw, what) => {
  if (typeof raw !== "string" || !ITEM.test(raw)) throw new Error(`${what} isn't a block or item id`);
  return bare(raw);
};

const count = (raw) => {
  if (!Number.isInteger(raw) || raw < 1 || raw > COUNT_MAX) throw new Error(`count is 1 to ${COUNT_MAX}`);
  return raw;
};

// A protected point as the wrapper sends it, [x, y, z, dim] with dim 0, 1 or 2.
const protectedPoint = (raw) => {
  if (!Array.isArray(raw) || raw.length !== 4) throw new Error("a protected point is [x, y, z, dim]");
  const [x, y, z, d] = raw;
  // A place saved without a height protects its whole column.
  const p = point(y === null ? { x, z } : { x, y, z }, "a protected point", false);
  if (![0, 1, 2].includes(d)) throw new Error("a protected point's dim is 0, 1 or 2");
  return { ...p, dim: DIMS[d] };
};
const DIMS = ["minecraft:overworld", "minecraft:nether", "minecraft:the_end"];

// The spot a protected set was sent for, [x, z, dim]: only a replace carries it.
const protectCenter = (raw) => {
  if (!Array.isArray(raw) || raw.length !== 3) throw new Error("center is [x, z, dim]");
  const [x, z, d] = raw;
  const p = point({ x, z }, "center", false);
  if (![0, 1, 2].includes(d)) throw new Error("center's dim is 0, 1 or 2");
  return { x: p.x, z: p.z, dim: DIMS[d] };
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
  if (raw.op === "spawn" && raw.at !== undefined) out.at = point(raw.at, "at");
  if (raw.op === "go_to") out.to = point(raw.to, "to", false);
  if (raw.op === "collect") Object.assign(out, { block: itemId(raw.block, "block"), count: count(raw.count) });
  if (raw.op === "craft") Object.assign(out, { item: itemId(raw.item, "item"), count: count(raw.count) });
  if (raw.op === "place") {
    out.block = itemId(raw.block, "block");
    out.at = raw.at === undefined || raw.at === "ahead" ? "ahead" : point(raw.at, "at");
  }
  if (raw.op === "say") out.text = sayText(raw.text);
  if (raw.op === "strip_mine") Object.assign(out, stripArgs(raw));
  if (raw.op === "mine_to") {
    const to = point(raw.to, "to");
    out.to = { x: Math.floor(to.x), y: Math.floor(to.y), z: Math.floor(to.z) };
  }
  if (raw.op === "look") Object.assign(out, lookArgs(raw));
  if (raw.op === "plan") {
    out.winding_down = raw.winding_down === true;
    out.fresh = raw.fresh === true;
    out.refused = raw.refused === true;
    if (typeof raw.blip === "string") out.blip = raw.blip.replace(/[\u0000-\u001f\u007f§]/g, " ").slice(0, 160);
  }
  if (raw.op === "home_wall" && raw.gate !== undefined) {
    if (!["open", "close"].includes(raw.gate)) throw new Error("gate is open or close");
    out.gate = raw.gate;
  }
  if (raw.op === "smelt") Object.assign(out, { item: itemId(raw.item, "item"), count: count(raw.count) });
  if (raw.op === "attack") out.mob = itemId(raw.mob, "mob");
  if (raw.op === "deposit") {
    if (raw.items === "all_but_kit") out.items = "all_but_kit";
    else if (Array.isArray(raw.items) && raw.items.length >= 1 && raw.items.length <= DEPOSIT_ITEMS_MAX) {
      out.items = raw.items.map((i) => itemId(i, "items"));
    } else throw new Error(`items is "all_but_kit" or a list of 1 to ${DEPOSIT_ITEMS_MAX} item ids`);
  }
  if (raw.op === "withdraw") Object.assign(out, { item: itemId(raw.item, "item"), count: count(raw.count) });
  if (raw.op === "follow") {
    if (typeof raw.player !== "string" || !GAMERTAG.test(raw.player)) throw new Error("player is a gamertag");
    out.player = raw.player;
  }
  if (raw.op === "protect") {
    if (!["replace", "add"].includes(raw.mode)) throw new Error("mode is replace or add");
    if (!Array.isArray(raw.points) || raw.points.length > PROTECT_CHUNK) {
      throw new Error(`points is a list of at most ${PROTECT_CHUNK}`);
    }
    Object.assign(out, { mode: raw.mode, points: raw.points.map(protectedPoint), done: raw.done === true });
    if (raw.mode === "replace") out.center = protectCenter(raw.center);
  }
  return out;
};

const whole = (v, name, lo, hi) => {
  if (!Number.isInteger(v) || v < lo || v > hi) throw new Error(`${name} is a whole number ${lo} to ${hi}`);
  return v;
};

/** A strip mine's shape, inside the caps that keep every dug block in the protected window. */
export const stripArgs = (raw) => {
  if (!Object.hasOwn(STRIP_DIRS, raw.dir)) throw new Error("dir is north, south, east or west");
  const out = {
    dir: raw.dir,
    down: whole(raw.down, "down", 0, STRIP_DOWN_MAX),
    length: whole(raw.length, "length", 1, STRIP_LENGTH_MAX),
    branch_every: whole(raw.branch_every ?? 0, "branch_every", 0, STRIP_LENGTH_MAX),
    branch_len: whole(raw.branch_len ?? 0, "branch_len", 0, BRANCH_LEN_MAX),
  };
  if (out.branch_every === 1) throw new Error("branch_every is 0 (no branches) or at least 2");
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

/** What `say` may send: one line, no § codes, at most SAY_MAX characters, and never a
 * command, whatever chat() would do with a leading `/` (B0 question 7). */
export const sayText = (raw) => {
  if (typeof raw !== "string") throw new Error("text is a string");
  const text = clean(raw).replace(/§./g, "").replace(/§/g, "").trim().slice(0, SAY_MAX).trim();
  if (!text) throw new Error("nothing to say");
  if (text.startsWith("/")) throw new Error("the bot never sends a command");
  return text;
};

/** Whether `say` may speak now: one line every SAY_GAP_TICKS. */
export const sayAllowed = (lastTick, tick) => lastTick === undefined || tick - lastTick >= SAY_GAP_TICKS;

// ---- walking --------------------------------------------------------------------------

const flat = (a, b) => Math.hypot(a.x - b.x, a.z - b.z);
export const dist = (a, b) => (a.y === undefined || b.y === undefined ? flat(a, b) : Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z));

/** How long a go_to may take, in ticks: 5 s a block of the straight-line distance, at
 * most 180 s, and never less than one hop's worth. */
export const goToTicks = (from, to) =>
  Math.round(Math.min(Math.max(dist(from, to), 2) * GO_TO_S_PER_BLOCK, GO_TO_MAX_S) * TPS);

/** The next hop's column: the target itself when it is close, else the point `len`
 * blocks along the straight line to it. */
export const hopToward = (from, to, len = HOP_MAX, turn = 0) => {
  const d = flat(from, to);
  if ((turn === 0 && d <= len) || d === 0) return { x: to.x, z: to.z };
  const step = Math.min(len, d);
  const a = (turn * Math.PI) / 180;
  const ux = (to.x - from.x) / d;
  const uz = (to.z - from.z) / d;
  return {
    x: from.x + step * (ux * Math.cos(a) - uz * Math.sin(a)),
    z: from.z + step * (ux * Math.sin(a) + uz * Math.cos(a)),
  };
};

/** A failed hop is tried again at half the length, never under 2 blocks. */
export const shorter = (len) => Math.max(2, Math.floor(len / 2));

const LEAVES = /_leaves$/;
const AIRS = new Set(["air", "cave_air", "void_air", "light_block", "structure_void"]);
// Ground cover a placement takes the place of, as the game does for a player. On the box
// a forest floor was leaf litter wherever the bot stood, so no spot was ever empty. Vines
// too: they hang in a dark oak forest's every gap, and a walk read them as walls.
const COVER = new Set([
  "short_grass", "fern", "dead_bush", "leaf_litter", "short_dry_grass", "snow_layer",
  "vine", "glow_lichen", "hanging_roots",
]);

/** The height to stand at in a column: above its topmost block, looking past leaves (a
 * tree's crown is no place to walk to) and the air between them. `idAt(y)` reads the
 * column; null when the column isn't loaded. */
export const standingY = (topY, idAt, minY = Y_MIN) => {
  if (topY === undefined || topY === null) return null;
  let y = topY;
  while (y > minY) {
    const id = bare(idAt(y));
    if (!LEAVES.test(id) && !AIRS.has(id)) break;
    y -= 1;
  }
  return y + 1;
};

/** A hop's state at its start. */
export const walkStart = (to, from, tick) => ({ to, start: tick, mark: tick, best: dist(from, to) });

/** One check of a hop: { walk, outcome } where outcome is null while it goes on. A hop
 * has no clock of its own: the verb's deadline covers the whole trip. */
export const walkStep = (walk, pos, tick, near = ARRIVE_BLOCKS) => {
  const d = dist(pos, walk.to);
  if (d <= near) return { walk, outcome: "arrived" };
  if (walk.best - d >= STUCK_MOVE) return { walk: { ...walk, best: d, mark: tick }, outcome: null };
  if (tick - walk.mark >= STUCK_TICKS) return { walk, outcome: "stuck" };
  return { walk, outcome: null };
};

// ---- the direct move ------------------------------------------------------------------
// On the box (2026-12-29) navigateToLocation planned no path across water, out of a
// ravine or up a 2-block step, at any heading. The walker's last try at a length is
// then a straight walk at the hop's target (moveToLocation), jumping where a player would.

// The most a direct move steps down, as a player walks off a ledge without fall damage.
export const DROP_MAX = 3;
// How far over its column's top block a spawn may stand before it's set down on it.
export const FALL_SAFE = 3;
/** The push up each loop its head is under water: on the box 0.3 rose it about 3 blocks in
 * 5 seconds from a lake floor, against the water's pull down. */
export const SWIM_LIFT = 0.3;
/** Looks, SET_DOWN_GAP ticks apart, for the column under a new spawn to be read: ten
 * seconds, as long as a body buried at full health lasts. Trial 41 (2027-01-01, a new
 * world) still suffocated on its first spawn with ten looks two ticks apart. */
export const SET_DOWN_TRIES = 40;
export const SET_DOWN_GAP = 5;
// Horizontal progress this slow for this long, at a 1-block step, is a jump.
export const JUMP_STALL_TICKS = 10;
export const JUMP_STALL_MOVE = 0.2;
const HAZARDS = new Set(["lava", "flowing_lava", "fire", "soul_fire", "magma"]);
export const isHazard = (id) => HAZARDS.has(bare(id));
const WATER = /^(flowing_)?water$/;
// What a body walks through: air, ground cover and water.
export const passable = (id) => AIRS.has(bare(id)) || COVER.has(bare(id)) || WATER.test(bare(id));
// A torch is never stood on: the home's own light its inner corners (routine.js).
const TORCHES = /^(wall_|soul_|soul_wall_|copper_|copper_wall_)?torch$/;

/** One column ahead of a direct move, read as `idAt(dy)` from foot height: { hazard } for
 * lava, fire or magma at the feet, the head or the floor it would land on; `deep` for
 * water 2 or more deep; else `solid`
 * (the foot block is), `step` (solid with open above: a 1-block step) and `drop`, how far
 * down the floor is, Infinity past DROP_MAX. Water counts as floor. */
export const aheadOf = (idAt) => {
  const foot = idAt(0);
  const head = idAt(1);
  if (isHazard(foot) || isHazard(head)) return { hazard: true };
  if (!passable(foot)) return { solid: true, step: passable(head), drop: 0 };
  // Open at the feet but not at the head (leaves under a canopy): no body gets through.
  if (!passable(head)) return { solid: true, step: false, drop: 0 };
  // A lake level with the shore: water at the feet and under them.
  if (WATER.test(bare(foot)) && WATER.test(bare(idAt(-1)))) return { solid: false, step: false, drop: 0, deep: true };
  for (let dy = 1; dy <= DROP_MAX + 1; dy++) {
    const id = idAt(-dy);
    if (isHazard(id)) return { hazard: true };
    // Water over water is too deep to wade: on the box (2026-12-29) a swimmer jumping
    // every step still sank in a lake and drowned. directStep lets one already in it on.
    if (WATER.test(bare(id)) && WATER.test(bare(idAt(-dy - 1)))) return { solid: false, step: false, drop: 0, deep: true };
    if (!AIRS.has(bare(id)) && !COVER.has(bare(id))) return { solid: false, step: false, drop: dy - 1 };
  }
  return { solid: false, step: false, drop: Infinity };
};

// How far ahead a direct move reads, and how finely: a loop is 5 ticks, about 1.1 blocks
// at a sprint, so a one-column look skipped a column at some starting offsets.
export const SWEEP_AHEAD = 2;
const SWEEP_STEP = 0.5;
// Half a player's width: a diagonal move clips the columns beside its line.
export const SWEEP_SIDE = 0.3;

/** Every block column the body sweeps over the next SWEEP_AHEAD blocks toward `to` (never
 * past it), sampled along the line and half a body to each side, nearest first, the
 * column it stands in left out. */
export const sweptColumns = (from, to) => {
  const d = flat(from, to);
  if (d === 0) return [];
  const ux = (to.x - from.x) / d;
  const uz = (to.z - from.z) / d;
  const seen = new Set([`${Math.floor(from.x)},${Math.floor(from.z)}`]);
  const out = [];
  const reach = Math.min(SWEEP_AHEAD, d);
  for (let t = SWEEP_STEP; t <= reach + 1e-9; t += SWEEP_STEP) {
    for (const side of [0, SWEEP_SIDE, -SWEEP_SIDE]) {
      const x = Math.floor(from.x + ux * t - uz * side);
      const z = Math.floor(from.z + uz * t + ux * side);
      const k = `${x},${z}`;
      if (seen.has(k)) continue;
      seen.add(k);
      out.push({ x, z });
    }
  }
  return out;
};

/** What lies ahead over all the swept columns: a hazard or a drop in any of them counts,
 * and it is a step only when some column is one and none is a wall. */
export const aheadAll = (columns) => {
  if (columns.some((c) => c.hazard)) return { hazard: true };
  const drop = columns.reduce((m, c) => Math.max(m, c.drop), 0);
  const wall = columns.some((c) => c.solid && !c.step);
  const step = columns.some((c) => c.step) && !wall;
  const deep = columns.some((c) => c.deep);
  return deep ? { step, wall, drop, deep } : { step, wall, drop };
};

/** A direct move's state at its start. */
export const directStart = (to, from, tick) => ({ to, mark: tick, best: flat(from, to) });

/** One step of a direct move, given what lies ahead (`aheadAll`), whether the target's own
 * standing block is a hazard, and whether the body is in water. `act` is "fail" (with
 * `why`), "jump" or "walk"; `walk` is the next state. Arrival and the stall that ends a try
 * are walkStep's, as for any hop. */
export const directStep = (walk, { pos, tick, ahead, targetHazard, inWater, deepHere = false }) => {
  if (targetHazard || ahead.hazard) return { walk, act: "fail", why: "hazard" };
  // Into deep water only from deep water (`deepHere`): a swimmer may swim on to the
  // shore, but one wading at its edge never walks in.
  if (ahead.deep && !deepHere) return { walk, act: "fail", why: "deep water" };
  if (ahead.drop > DROP_MAX) return { walk, act: "fail", why: "drop" };
  const d = flat(pos, walk.to);
  let w = walk;
  if (walk.best - d >= JUMP_STALL_MOVE) w = { ...walk, best: d, mark: tick };
  // The game has no held jump: a jump every step keeps a swimmer at the surface.
  if (inWater) return { walk: w, act: "jump" };
  if (tick - w.mark < JUMP_STALL_TICKS) return { walk: w, act: "walk" };
  if (ahead.step) return { walk: { ...w, mark: tick }, act: "jump" };
  // A face of 2 or more blocks: the driver digs a step into it (climbPlan).
  if (ahead.wall) return { walk: { ...w, mark: tick }, act: "climb" };
  // At the bottom of a hole with no face to dig into: pillaring up is B1c's.
  if (walk.to.y - pos.y > DROP_MAX) return { walk: w, act: "fail", why: "too deep" };
  return { walk: w, act: "walk" };
};

// ---- climbing: a step dug into a face ------------------------------------------------
// On the box (2026-12-29) 3 of 4 straight walks stopped at stone faces of 2 or more
// blocks. A player gets up one by digging a stair: clear the two blocks above the face's
// first one, and the headroom over themself for the jump, then step up. One level a climb.

// Climbs in one hop (16 blocks): a face taller than this is no hill to stair up.
export const CLIMBS_MAX = 8;
// A mine's way back stuck on a clear step: backed off and tried again this many times.
export const WAY_BACKS = 3;
// A stair dug up to a goal overhead: the headings tried, and its most steps.
export const HEADINGS4 = [[1, 0], [0, 1], [-1, 0], [0, -1]];
export const UP_STEPS = 24;
// A stair step's own time: three blocks dug, by hand at worst, and the step.
export const UP_STEP_TICKS = 500;
// A tower step: how high off its block the bot is before one goes under it, how often it
// jumps for it, and how long a step may take.
export const PILLAR_RISE = 1.05;
export const PILLAR_JUMP_TICKS = 12;
export const PILLAR_TICKS = 100;
export const TOWER_KEEP = 4;
// A new body this far under its column's top is in a cave: set on the ground above.
export const SPAWN_CAVE_DEPTH = 8;
export const SPAWN_BED_NEAR = 4;
// A read in a chunk not loaded and ticking, and how many loops a task waits out such reads.
export const UNLOADED = /not in a chunk currently loaded|LocationInUnloadedChunk/;
export const UNLOADED_LOOPS = 40;
// Kinds a collect takes only from near its own level, and how far under its feet.
export const SURFACE_KINDS = new Set(["dirt", "grass_block"]);
export const SURFACE_BELOW = 3;
// Out of shallow water at a bank: how many blocks a walk puts under its feet.
export const WADES_MAX = 3;
// How near its goal's column the bot must be for the stair up: a walk there came this close.
export const UP_NEAR = 3;
// One climb's digging, all three blocks and any sand or gravel that falls in.
export const CLIMB_TICKS = 30 * TPS;
// How recently the protected points must have landed for a go_to to climb: the backend
// sends them just before the verb.
export const PROTECT_FRESH_TICKS = 10 * TPS;
// Longer than any natural block takes to dig with the tool for it (deepslate with a
// wooden pickaxe, about 4.5 s): a block unchanged past this fell back in, the same kind.
export const REDIG_TICKS = 6 * TPS;
// Stone soft enough to dig bare-handed in a climb out of a pit (7.5 s a block at most by
// hand, so the three a climb may dig fit its CLIMB_TICKS), and that dig's longer window.
const HAND_DIG = new Set(["stone", "andesite", "diorite", "granite", "tuff", "calcite", "sandstone", "red_sandstone", "dripstone_block"]);
export const byHand = (id) => HAND_DIG.has(bare(id));
export const HAND_REDIG_TICKS = 9 * TPS;
// Blocks that fall when what holds them up is dug.
const GRAVITY = /(^|_)(sand|gravel|concrete_powder)$|anvil|pointed_dripstone|scaffolding/;
export const falls = (id) => GRAVITY.test(bare(id));
// Water by another name: plants that only grow in it, and its current.
const WET = /^(flowing_)?water$|kelp|seagrass|bubble_column|sea_pickle/;
export const isWet = (id) => WET.test(bare(id ?? ""));

/** Where a step is dug, from foot position `pos` toward `to`: `col`, the next column
 * along the heading's larger axis, and the blocks to clear in order (the headroom over
 * the bot, then the column's two above its foot block). Null when that column's foot
 * block is open, so there is no face to step onto. `idAt(x, y, z)` reads a block. */
/** The level of the block the bot's feet are in. On mud, soul sand or farmland they are a
 * little under the block's top, in the block it stands on: trial 55 (2027-01-01, a
 * mangrove swamp) read every mud block ahead as a step up, and each leg out stuck a few
 * blocks on. A slab or a bed (half high) is still the block its feet are in. */
export const feetY = (y) => Math.floor(y + 0.25);

export const climbPlan = (pos, to, idAt) => {
  const x = Math.floor(pos.x);
  const y = feetY(pos.y);
  const z = Math.floor(pos.z);
  const dx = to.x - pos.x;
  const dz = to.z - pos.z;
  if (dx === 0 && dz === 0) return null;
  const col = Math.abs(dx) >= Math.abs(dz) ? { x: x + Math.sign(dx), z } : { x, z: z + Math.sign(dz) };
  if (passable(idAt(col.x, y, col.z))) {
    // Open at the feet, shut at the head: the head block is dug and the bot walks on.
    if (passable(idAt(col.x, y + 1, col.z))) return null;
    if (GRAVITY.test(bare(idAt(col.x, y + 2, col.z)))) return null;
    return { col, blocks: [{ x: col.x, y: y + 1, z: col.z }], flat: true };
  }
  // Sand or gravel over the headroom would fall onto the bot's head once it is dug.
  if (!passable(idAt(x, y + 2, z)) && GRAVITY.test(bare(idAt(x, y + 3, z)))) return null;
  const blocks = [
    { x, y: y + 2, z },
    { x: col.x, y: y + 1, z: col.z },
    { x: col.x, y: y + 2, z: col.z },
  ];
  return { col, blocks };
};

/** Down off a leaf canopy, from foot position `pos`: the leaf block under the bot to dig,
 * when the floor below it is at most DROP_MAX further down and no hazard. Null when the
 * bot stands on anything but leaves, or the fall would be longer. A drop ahead off a
 * canopy is otherwise a dead end: every way off it is a fall. */
export const descendPlan = (pos, idAt) => {
  const y = feetY(pos.y);
  // Every column the body overlaps, half a body to each side: the one holding it up is
  // dug, and a hazard under any of them, where it may land, rules the drop out.
  const cols = [];
  const seen = new Set();
  for (const [ox, oz] of [[0, 0], [SWEEP_SIDE, 0], [-SWEEP_SIDE, 0], [0, SWEEP_SIDE], [0, -SWEEP_SIDE], [SWEEP_SIDE, SWEEP_SIDE], [SWEEP_SIDE, -SWEEP_SIDE], [-SWEEP_SIDE, SWEEP_SIDE], [-SWEEP_SIDE, -SWEEP_SIDE]]) {
    const x = Math.floor(pos.x + ox);
    const z = Math.floor(pos.z + oz);
    if (!seen.has(`${x},${z}`)) {
      seen.add(`${x},${z}`);
      cols.push({ x, z });
    }
  }
  for (const c of cols) {
    for (let dy = 1; dy <= DROP_MAX + 2; dy++) if (isHazard(idAt(c.x, y - dy, c.z))) return null;
  }
  const held = cols.find((c) => !AIRS.has(bare(idAt(c.x, y - 1, c.z))) && !COVER.has(bare(idAt(c.x, y - 1, c.z))));
  if (!held || !LEAVES.test(bare(idAt(held.x, y - 1, held.z)))) return null;
  // The floor it lands on: a fall of dy - 1, DROP_MAX at most, and never deep water.
  for (let dy = 2; dy <= DROP_MAX + 1; dy++) {
    const id = bare(idAt(held.x, y - dy, held.z));
    if (AIRS.has(id) || COVER.has(id)) continue;
    if (WATER.test(id) && WATER.test(bare(idAt(held.x, y - dy - 1, held.z)))) return null;
    return { blocks: [{ x: held.x, y: y - 1, z: held.z }] };
  }
  return null;
};

/** Why the bot may not dig this block out of its way, or null if it may: only natural
 * blocks, and never one with lava, fire or water beside it, which would pour into the
 * step. `around` is the ids of its six neighbors. */
export const climbRefusal = (id, around) => {
  if (!NATURAL.has(bare(id))) return `${bare(id)} isn't a natural block the bot may dig through`;
  if (around.some((n) => isHazard(n) || WET.test(bare(n)))) return "lava or water is behind it";
  return null;
};

// ---- the ticking area -----------------------------------------------------------------

/** The area is moved once the bot is within a chunk of its edge. */
export const areaNeedsMove = (center, pos) =>
  !center || flat(center, pos) >= (AREA_CHUNKS - 1) * 16 || center.dim !== undefined && pos.dim !== undefined && center.dim !== pos.dim;

const block = (v) => Math.floor(v);
export const areaAdd = (pos, name = AREA_NAME) =>
  `tickingarea add circle ${block(pos.x)} ${block(pos.y)} ${block(pos.z)} ${AREA_CHUNKS} ${name}`;
export const areaRemove = (name = AREA_NAME) => `tickingarea remove ${name}`;
/** The name the next area takes: the one the current area hasn't. */
export const areaNext = (current) => (current?.name === AREA_NAMES[0] ? AREA_NAMES[1] : AREA_NAMES[0]);

// ---- what the bot may break, and with what --------------------------------------------

const WOODS = ["oak", "spruce", "birch", "jungle", "acacia", "dark_oak", "mangrove", "cherry", "pale_oak"];
export const LOGS = WOODS.map((w) => `${w}_log`);
export const PLANKS = WOODS.map((w) => `${w}_planks`);
const ORES = ["coal", "iron", "copper", "gold", "diamond", "redstone", "lapis", "emerald"];
const ORE_IDS = [...ORES.map((o) => `${o}_ore`), ...ORES.map((o) => `deepslate_${o}_ore`), "nether_gold_ore", "quartz_ore"];

// Natural blocks only (§B1 "No griefing"): no crops, since those are player farms, and
// nothing a player usually builds with (no planks, cobblestone or bricks).
export const NATURAL = new Set([
  ...LOGS,
  ...WOODS.map((w) => `${w}_leaves`), "azalea_leaves", "azalea_leaves_flowered",
  "dirt", "grass_block", "coarse_dirt", "podzol", "sand", "red_sand", "gravel", "clay",
  "stone", "granite", "diorite", "andesite", "deepslate", "tuff", "calcite", "sandstone", "red_sandstone",
  "netherrack",
  // A mangrove swamp's ground: trial 55 (2027-01-01, a new world) was walled in by roots
  // over mud on every leg out, and couldn't dig its way up any of them.
  "mud", "muddy_mangrove_roots", "mangrove_roots", "moss_block", "rooted_dirt", "mycelium",
  ...ORE_IDS,
]);

// ---- strip mining (§B1c) ---------------------------------------------------------------
// Down a 2x2 spiral stair to the depth asked, then a 1x2 tunnel with 1x2 side branches,
// planned block by block here and dug by the pack with no model call per block. The way
// back is the stand spots in reverse: every stair step is one jump up.

// What a strip mine digs: the ground on the way down and the stone around ores, never a
// player's build. Sand is left out: it falls in on the bot.
export const MINE = new Set([
  "stone", "deepslate", "tuff", "granite", "diorite", "andesite", "calcite", "dirt",
  "coarse_dirt", "grass_block", "podzol", "gravel", "clay", ...ORES.map((o) => `${o}_ore`),
  ...ORES.map((o) => `deepslate_${o}_ore`),
]);
export const isOre = (id) => /_ore$/.test(bare(id));
// What a strip mine lays where a stair step's floor is missing (a slope at the start):
// the plain blocks it digs up.
export const FILL = new Set(["cobblestone", "cobbled_deepslate", "dirt", "stone", "deepslate", "tuff", "granite", "diorite", "andesite"]);
/** Whether a missing floor (one open block over solid ground, no fluid) may be filled. */
export const fillable = (floor, below) =>
  passable(floor) && !WET.test(bare(floor)) && !passable(below) && !isHazard(below) && !WET.test(bare(below));
// Every dug block stays within the 40 blocks the protected points cover around the spot
// they were sent for (the bot's, just before the verb): 2 for the stair, the rest tunnel.
export const STRIP_LENGTH_MAX = 32;
export const STRIP_DOWN_MAX = 48;
export const BRANCH_LEN_MAX = 4;
// Per move: a dig of up to 3 blocks and a step.
export const STRIP_MOVE_TICKS = 8 * TPS;
// A block's allowance in the mine's deadline: deepslate with a wooden pickaxe is ~4.5 s.
export const STRIP_BLOCK_TICKS = 6 * TPS;
// Falling gravel or sand refills a dug block: dug again at most this many times a move.
export const REDIGS_MAX = 8;
export const STRIP_MAX_TICKS = 15 * 60 * TPS;
export const ORES_REPORTED = 32;
const STRIP_DIRS = { north: [0, -1], south: [0, 1], east: [1, 0], west: [-1, 0] };

/** Why a strip mine may not dig this block, or null if it may (open blocks are passed
 * over by the caller): only MINE, and never with lava, fire or water beside it, which
 * ends the mine instead of flooding it. */
// What a hole digs besides: a desert's or snowfield's ground. Trial 45 (2027-01-01) was
// refused every hole on sand and died for want of one; a shaft's sand walls stand, and the
// stair's falling sand is dug again as it comes down. Never ice, which leaves water.
export const HOLE_SOFT = new Set(["sand", "red_sand", "sandstone", "red_sandstone", "snow", "mud", "moss_block", "mycelium", "rooted_dirt", "packed_mud"]);

export const mineRefusal = (id, around, also = null) => {
  if (around.some((n) => isHazard(n))) return "lava or fire is next to the next block";
  if (around.some((n) => WET.test(bare(n)))) return "water is next to the next block";
  if (!MINE.has(bare(id)) && !also?.has(bare(id))) return `${bare(id)} is in the way, and a strip mine digs only stone, dirt and ores`;
  return null;
};

/** The moves of a strip mine from the floor-level spot `start` (where the bot stands):
 * each { dig: [blocks, in order], to: the spot to stand at after }. `down` stair steps
 * round a 2x2 spiral (each one block lower, its column cleared from the new floor to one
 * over the old head), then `length` tunnel blocks `dir`ward, and every `branchEvery`
 * blocks a branch of `branchLen` to each side and back. */
export const stripPlan = (start, { dir, down, length, branchEvery = 0, branchLen = 0 }) => {
  const [dx, dz] = STRIP_DIRS[dir];
  const moves = [];
  const x0 = Math.floor(start.x);
  const z0 = Math.floor(start.z);
  let y = Math.floor(start.y);
  // The spiral's corners, turning toward `dir`'s right. The bot starts at the corner
  // that makes the last step land on ring[1], the square's front corner: a tunnel from
  // any other corner would run through the stair and dig out a step's floor.
  const ring = [[0, 0], [dx, dz], [dx - dz, dz + dx], [-dz, dx]];
  let i = (((1 - down) % 4) + 4) % 4;
  const [ox, oz] = ring[i];
  const corner = (k) => ({ x: x0 + ring[k][0] - ox, z: z0 + ring[k][1] - oz });
  for (let n = 0; n < down; n++) {
    i = (i + 1) % 4;
    const c = corner(i);
    moves.push({ dig: [{ ...c, y: y + 1 }, { ...c, y }, { ...c, y: y - 1 }], to: { ...c, y: y - 1 } });
    y -= 1;
  }
  const base = corner(i);
  const tunnel = (c) => ({ dig: [{ ...c, y: y + 1 }, { ...c, y }], to: { ...c, y } });
  for (let k = 1; k <= length; k++) {
    const c = { x: base.x + dx * k, z: base.z + dz * k };
    moves.push(tunnel(c));
    if (branchEvery > 0 && branchLen > 0 && k % branchEvery === 0) {
      for (const side of [1, -1]) {
        const [sx, sz] = [-dz * side, dx * side];
        for (let j = 1; j <= branchLen; j++) moves.push(tunnel({ x: c.x + sx * j, z: c.z + sz * j }));
        for (let j = branchLen - 1; j >= 0; j--) moves.push({ dig: [], to: { x: c.x + sx * j, y, z: c.z + sz * j } });
      }
    }
  }
  return moves;
};

// mine_to: how far a dug-to block may be from where the bot starts. Down as deep as a
// strip mine's stairs; up only a little, as a stair up is dug into the ceiling.
export const MINE_TO_SIDE = 24;
export const MINE_TO_DOWN = STRIP_DOWN_MAX;
export const MINE_TO_UP = 8;

/** Why a `mine_to` from `start` (the floor-level spot the bot stands at) to the block
 * `to` may not be planned, or null. */
export const mineToRefusal = (start, to) => {
  const dx = to.x - Math.floor(start.x);
  const dy = to.y - Math.floor(start.y);
  const dz = to.z - Math.floor(start.z);
  if (Math.abs(dx) > MINE_TO_SIDE || Math.abs(dz) > MINE_TO_SIDE) return `the block is more than ${MINE_TO_SIDE} blocks away across`;
  if (-dy > MINE_TO_DOWN) return `the block is more than ${MINE_TO_DOWN} blocks down`;
  if (dy > MINE_TO_UP) return `the block is more than ${MINE_TO_UP} blocks up`;
  if (dy > Math.abs(dx) + Math.abs(dz)) return "the block is too steeply above to dig a stair up to";
  if (dx === 0 && dz === 0 && dy >= -1 && dy <= 1) return "the bot is already at that block";
  if (dx === 0 && dz === 0 && dy === -2) return "the block is right under the one the bot stands on: step a block aside first";
  return null;
};

/** Whether a plan ever digs a block that a spot it stood at earlier stands on: the way
 * home walks back over every one of them. */
export const undercuts = (start, moves) => {
  const floors = new Set([`${Math.floor(start.x)},${Math.floor(start.y) - 1},${Math.floor(start.z)}`]);
  for (const m of moves) {
    if (m.dig.some((d) => floors.has(`${d.x},${d.y},${d.z}`))) return true;
    floors.add(`${m.to.x},${m.to.y - 1},${m.to.z}`);
  }
  return false;
};

// One way to dig to a block: `aside` steps `asideDir`ward at the start's height, a spiral
// turning `spiralDir`ward when it is steeper than a stair, then stairs and a tunnel.
const tunnelTo = (start, to, aside, asideDir, spiralDir) => {
  const moves = [];
  let p = { x: Math.floor(start.x), y: Math.floor(start.y), z: Math.floor(start.z) };
  const across = (q) => Math.abs(to.x - q.x) + Math.abs(to.z - q.z);
  const dirTo = (q) =>
    Math.abs(to.x - q.x) >= Math.abs(to.z - q.z) ? [Math.sign(to.x - q.x), 0] : [0, Math.sign(to.z - q.z)];
  for (let k = 0; k < aside; k++) {
    const c = { x: p.x + STRIP_DIRS[asideDir][0], z: p.z + STRIP_DIRS[asideDir][1] };
    moves.push({ dig: [{ ...c, y: p.y + 1 }, { ...c, y: p.y }], to: { ...c, y: p.y } });
    p = { ...c, y: p.y };
  }
  const spiral = Math.max(0, Math.min(p.y - to.y, p.y - to.y - across(p) + 2));
  if (spiral > 0) {
    const stairs = stripPlan(p, { dir: spiralDir, down: spiral, length: 0 });
    moves.push(...stairs);
    p = { ...stairs.at(-1).to };
  }
  for (let guard = 0; guard < 200 && (p.x !== to.x || p.y !== to.y || p.z !== to.z); guard++) {
    const [dx, dz] = across(p) > 0 ? dirTo(p) : [0, 0];
    const c = { x: p.x + dx, z: p.z + dz };
    if (p.y > to.y && across(p) > 0) {
      moves.push({ dig: [{ ...c, y: p.y + 1 }, { ...c, y: p.y }, { ...c, y: p.y - 1 }], to: { ...c, y: p.y - 1 } });
      p = { ...c, y: p.y - 1 };
    } else if (p.y < to.y && across(p) > 0) {
      // Head room over the spot it jumps from, then the step's two blocks.
      moves.push({ dig: [{ x: p.x, y: p.y + 2, z: p.z }, { ...c, y: p.y + 1 }, { ...c, y: p.y + 2 }], to: { ...c, y: p.y + 1 } });
      p = { ...c, y: p.y + 1 };
    } else if (p.y === to.y) {
      moves.push({ dig: [{ ...c, y: p.y + 1 }, { ...c, y: p.y }], to: { ...c, y: p.y } });
      p = { ...c, y: p.y };
    } else return null;
  }
  return p.x === to.x && p.y === to.y && p.z === to.z ? moves : null;
};

/** The moves of a tunnel from `start` (floor level, where the bot stands) to the block
 * `to`, ending by digging it and standing in its spot, in strip mine's move shape, or
 * null when no way tried is safe. Steeper than a stair can go, it first spirals down as a
 * strip mine does; then it stairs down or up a block per step along the longer way
 * across, and tunnels the rest at the block's height. Of the ways tried (the spiral
 * turned each way, and a few steps aside first, for a block right underneath), the
 * shortest that never digs out a floor it stood on wins. */
export const mineToPlan = (start, to) => {
  const dirs = Object.keys(STRIP_DIRS);
  let best = null;
  for (const aside of [0, 2, 3]) {
    for (const asideDir of aside ? dirs : ["north"]) {
      for (const spiralDir of dirs) {
        const moves = tunnelTo(start, to, aside, asideDir, spiralDir);
        if (moves && !undercuts(start, moves) && (!best || moves.length < best.length)) best = moves;
      }
    }
    if (best) return best;
  }
  return null;
};

/** Where on a mine's way out (`spots`, the last its start) to begin from `pos`: the
 * nearest spot, as a reflex may have moved the bot along the tunnel. */
export const wayOutFrom = (spots, pos) => {
  let best = 0;
  for (let i = 1; i < spots.length; i++) if (dist(pos, center(spots[i])) < dist(pos, center(spots[best]))) best = i;
  return best;
};
const center = (s) => ({ x: s.x + 0.5, y: s.y, z: s.z + 0.5 });

// A hillside's surface, dug out of a hole's stair as rock is.
const TOPSOIL = /(^|_)(grass_block|podzol|mycelium|moss_block|mud|snow_block|dirt_path|rooted_dirt|coarse_dirt|sand|red_sand)$/;
/** Plain ground, natural earth or rock, never a player's cobblestone: what the bot may dig
 * out of its way without a mine's checks. */
export const isEarth = (id) => (ROCK.test(bare(id ?? "")) || TOPSOIL.test(bare(id ?? ""))) && !/cobble/.test(bare(id ?? ""));

// hole_up (§B2b): a night out of bed spent three blocks down a shaft under a cover block
// (the box, 2026-12-30: mobs about the home all night stopped the sleep and killed the bot
// four times). Out once the sun is well up, by a stair of three steps dug to one side.
export const HOLE_DEEP = 3;
// Out well after sunup, once the night's zombies have burned: trial 45 (2027-01-01)
// climbed out at tick 500 into a zombie still standing by the hole and was killed. The
// longest wait covers a hole dug at dusk (11000) until then.
export const HOLE_OUT_TICKS = 2000;
export const HOLE_MAX_TICKS = 16000;
export const HOLE_COVER_TICKS = 40;
// A hole begun by day is a rest out of a shooter's arrows: out once healed to
// REST_HOLE_HEALTH (the routine's REST_UNTIL), or after REST_HOLE_TICKS (its REST_MAX_TICKS).
export const REST_HOLE_HEALTH = 18;
export const REST_HOLE_TICKS = 2400;
export const HOLE_FACES = { north: "South", south: "North", east: "West", west: "East" };

/** Whether the sun is up enough to leave a hole: undead burn, and the routine's day. */
export const holeDaylight = (t) => t >= HOLE_OUT_TICKS && t < 11000;

/** The hole for a bot standing on the block under `start` (its feet's column), from what
 * `idAt(loc)` reads: the shaft dug down from the ground block, its floor solid, and a stair
 * out to the first side whose three steps stand on solid blocks under open air. Each block
 * dug has open air (or a dug block) over it, so nothing on top (a bed, a chest) falls.
 * { shaft, bottom, cover, coverOn: { at, face }, out: { dig, steps } } or { refuse }. */
export const holePlan = (start, idAt, { slope = true } = {}) => {
  const x = Math.floor(start.x);
  const z = Math.floor(start.z);
  const g = feetY(start.y) - 1;
  const at = (dx, y, dz) => ({ x: x + dx, y, z: z + dz });
  const solid = (l) => !passable(idAt(l)) && !isHazard(idAt(l));
  const open = (l) => passable(idAt(l)) && !WATER.test(bare(idAt(l)));
  if (!solid(at(0, g, 0))) return { refuse: "stand on solid ground to dig a hole" };
  if (!open(at(0, g + 1, 0)) || !open(at(0, g + 2, 0))) return { refuse: "no room over the hole" };
  if (!solid(at(0, g - HOLE_DEEP, 0))) return { refuse: "a cave or a drop is under the hole" };
  const shaft = [0, 1, 2].map((d) => at(0, g - d, 0));
  // Walled in below the cover: a side open at the body's height lets a mob in.
  const walls = [g - 1, g - 2].flatMap((y) => Object.values(STRIP_DIRS).map(([dx, dz]) => at(dx, y, dz)));
  if (!walls.every(solid)) return { refuse: "a cave is beside the hole" };
  // A side with open air over its stair first; on a slope (trial 41, 2027-01-01: every
  // spot on a hillside refused), one whose air is plain earth or rock, dug out before the
  // shaft, with nothing over it that would fall in.
  const clearable = (l) => open(l) || (isEarth(idAt(l)) && !falls(idAt(l)) && !falls(idAt({ ...l, y: l.y + 1 })));
  for (const fits of slope ? [open, clearable] : [open]) {
    for (const [dir, [dx, dz]] of Object.entries(STRIP_DIRS)) {
      const n = (k, y) => at(dx * k, y, dz * k);
      // Each step's floor solid, the ground block the cover goes against solid, and the
      // air over the top of the stair open: a jump up one needs three open over its floor.
      const floors = [n(1, g - 2), n(2, g - 1), n(3, g), n(1, g)];
      const air = [n(2, g + 2), n(3, g + 2), n(1, g + 1), n(2, g + 1), n(3, g + 1)];
      if (!floors.every(solid) || !air.every(fits)) continue;
      // The cover sits in the shaft's top, placed against the first step's ground block.
      return {
        shaft,
        clear: air.filter((l) => !open(l)),
        bottom: at(0, g - 2, 0),
        cover: at(0, g, 0),
        coverOn: { at: n(1, g), face: HOLE_FACES[dir] },
        out: { dig: [at(0, g, 0), n(1, g - 1), n(1, g), n(2, g)], steps: [n(1, g - 1), n(2, g), n(3, g + 1)] },
      };
    }
  }
  return { refuse: "no side to dig a way out of a hole to" };
};

// The home's wall (§B2b, after trial 10, 2026-12-31: three zombies at once at the bed by a
// rainy day killed it in minutes). A ring of plain blocks WALL_RADIUS out from the bed,
// two over the ground outside it (up to four over the bed's floor), with a gate on its first
// open side that the bot closes behind it at dusk and opens in the morning.
export const WALL_RADIUS = 3;
// The ring of torches outside the wall: creepers that blew up the bed came from the dark
// beyond it (trials 17 to 22, 2026-12-31).
export const TORCH_RING = 8;
export const WALL_BLOCK_TICKS = 40;

/** The walk's legs through the home's gate, when it crosses the wall: the gate's inner then
 * outer spot going out, the other way coming in, and none when it stays one side. Trial
 * 13's bot, walled in with its gate open, walked into the wall toward a mine three times.
 * A spot that isn't out past the gate's side is reached round the ring's outside corners,
 * one for a spot beside it, two for one behind it, as a straight line from the gate would
 * cross the home. `rec` is the wall record ({ bed, gateIn, gateOut }); `pos` and `to` are
 * {x, z}. */
export const gateLegs = (rec, pos, to) => {
  const [bx, by, bz] = rec.bed;
  const rel = (p) => [p.x - bx - 0.5, p.z - bz - 0.5];
  const inside = (p) => Math.max(...rel(p).map(Math.abs)) < WALL_RADIUS;
  const mid = (l) => ({ x: l.x + 0.5, y: l.y, z: l.z + 0.5 });
  const from = inside(pos);
  if (from === inside(to)) return [];
  const out = rel(from ? to : pos);
  const g = [Math.sign(rec.gateOut.x - bx), Math.sign(rec.gateOut.z - bz)];
  const side = [g[1], g[0]].map(Math.abs);
  const lateral = out[0] * side[0] + out[1] * side[1];
  const l = lateral < 0 ? -1 : 1;
  const ahead = out[0] * g[0] + out[1] * g[1];
  const far = WALL_RADIUS + 2;
  // No height: the walker reads the ground's at each corner.
  const corner = (k) => ({ x: bx + 0.5 + far * (k * g[0] + l * side[0]), z: bz + 0.5 + far * (k * g[1] + l * side[1]) });
  const behind = ahead < 0 && Math.abs(lateral) < WALL_RADIUS + 1;
  const round = ahead >= WALL_RADIUS + 1 ? [] : behind ? [corner(1), corner(-1)] : [corner(1)];
  const legs = [mid(rec.gateIn), mid(rec.gateOut), ...round];
  return from ? legs : legs.reverse();
};
export const WALL_STAND_REACH = 2.5;
// A block a mob can't walk through, or a full one of the bot's own home: one standing in
// the ring is part of the wall. Anything else (a flower, a slab, a fence) is no wall and
// no place for one.
const WALL_SOLID = /(stone|cobble|deepslate|dirt|grass_block|podzol|mycelium|mud|clay|sand|gravel|_log$|_wood$|planks|leaves|tuff|granite|diorite|andesite|bricks?$|_ore$|terracotta|concrete|chest|furnace|crafting_table|bookshelf|glass$|calcite|basalt|blackstone|obsidian)/;
const NOT_WALL = /slab|stairs|_wall$|fence|door|button|pressure|sign|carpet|torch|rail|banner|pane|bed$|pointed/;
const TREE = /leaves|_log$|_wood$/;
const wallSolid = (id) => WALL_SOLID.test(bare(id)) && !NOT_WALL.test(bare(id));
// The home's own blocks it opens: never part of a wall, which would bury or block them.
const STATIONS = /^(chest|trapped_chest|barrel|(lit_)?furnace|crafting_table|(.*_)?bed)$/;

/** The wall for the bed at `bed` ([x, y, z], the block the bed stands in), from what
 * `idAt(loc)` reads: `fill`, the spots to place, each column bottom up (a one-block dip
 * under the ring filled first), each with the inside spot it is built from; `gate`, the
 * two spots left open (`gate` given: the ones a wall already built keeps, whatever fills
 * them now); `gateIn` and `gateOut`, where the gate is worked from. Each column stands two
 * over the highest ground beside it outside, so nothing walks or jumps over. `lasting`
 * on a refusal: the ground or the home's own blocks, which a later try won't change.
 * { fill, gate, gateIn, gateOut } or { refuse, lasting }. */
export const wallPlan = (bed, idAt, gate) => {
  const [bx, by, bz] = bed;
  const r = WALL_RADIUS;
  const open = (l) => isOpen(idAt(l));
  const wet = (l) => WATER.test(bare(idAt(l))) || isHazard(idAt(l));
  const loc = (x, y, z) => ({ x, y, z });
  const no = (why) => ({ refuse: why, lasting: true });
  // Where a column can be stood on, the bed's own floor first, a block up or down next:
  // ground on the box is rarely flat (trial 11, 2026-12-31).
  // Never on the home's chest, bed or stations: the bot can't path up onto a chest
  // (trial 13 built 46 of 50 and stuck on the last four, from the chest's top).
  const standAt = (x, z) => {
    for (const y of [by, by + 1, by - 1]) {
      const under = idAt(loc(x, y - 1, z));
      if (open(loc(x, y, z)) && open(loc(x, y + 1, z)) && !passable(under) && !STATIONS.test(bare(under)) && !TORCHES.test(bare(under))) return loc(x, y, z);
    }
    return null;
  };
  const stands = [];
  for (let dx = 1 - r; dx < r; dx++) {
    for (let dz = 1 - r; dz < r; dz++) {
      const s = standAt(bx + dx, bz + dz);
      if (s) stands.push(s);
    }
  }
  if (!stands.length) return no("no room inside the wall to build it from");
  // A ring column's ground: its floor block (the bed's floor level, or one down in a dip,
  // any solid block) and the full blocks on it unbroken, not a leaf or a ledge over open
  // air, which would leave the gap under it. by - 3 for none: the ground drops away.
  const groundTop = (x, z) => {
    let y;
    if (!passable(idAt(loc(x, by - 1, z)))) y = by - 1;
    else if (!passable(idAt(loc(x, by - 2, z)))) y = by - 2;
    else return by - 3;
    while (y < by + 2 && wallSolid(idAt(loc(x, y + 1, z)))) y += 1;
    return y;
  };
  // The ground beside it outside, counted high: the highest full block, over a cave or not.
  // A tree's leaves and trunk from two up are no bank (trial 13's home sits under an oak),
  // and three up counts only on ground two up: a stray block up there is no bank either.
  const outsideTop = (x, z) => {
    let top = by - 3;
    for (let y = by - 2; y <= by + 3; y++) {
      const id = idAt(loc(x, y, z));
      if (!wallSolid(id) || (y >= by + 2 && TREE.test(bare(id))) || (y === by + 3 && top !== by + 2)) continue;
      top = y;
    }
    return top;
  };
  // How high a ring column stands: two over the highest ground beside it outside, and
  // never under the inside's two.
  const topAt = (x, z, dx, dz) => {
    const outside = [];
    for (const ox of [-1, 0, 1]) for (const oz of [-1, 0, 1]) if (Math.max(Math.abs(dx + ox), Math.abs(dz + oz)) === r + 1) outside.push([x + ox, z + oz]);
    return Math.max(by + 1, ...outside.map(([ox, oz]) => outsideTop(ox, oz) + 2));
  };
  // The gate: on the first side, south then north, east and west, whose column is open two
  // high over its ground and can be stood on just inside and just outside.
  let gateSpots = gate;
  let gateIn;
  let gateOut;
  const sides = [[0, 1], [0, -1], [1, 0], [-1, 0]];
  for (const [sx, sz] of sides) {
    const gx = bx + sx * r;
    const gz = bz + sz * r;
    const g = standAt(gx, gz);
    const inner = standAt(gx - sx, gz - sz);
    const outer = standAt(gx + sx, gz + sz);
    if (gate) {
      if (gate[0].x !== gx || gate[0].z !== gz) continue;
      gateIn = inner ?? loc(gx - sx, gate[0].y, gz - sz);
      gateOut = outer ?? loc(gx + sx, gate[0].y, gz + sz);
      break;
    }
    if (!g || !inner || !outer) continue;
    // Shut, its two blocks stand as high as a ring column there must: a gate low in a dip
    // would be a step in.
    if (g.y + 1 < topAt(gx, gz, sx * r, sz * r)) continue;
    gateSpots = [g, loc(g.x, g.y + 1, g.z)];
    gateIn = inner;
    gateOut = outer;
    break;
  }
  if (!gateSpots || !gateIn) return no("no side of the home with room for a gate");
  const isGate = (x, z) => gateSpots.some((g) => g.x === x && g.z === z);
  const fill = [];
  for (let dx = -r; dx <= r; dx++) {
    for (let dz = -r; dz <= r; dz++) {
      if (Math.max(Math.abs(dx), Math.abs(dz)) !== r) continue;
      const x = bx + dx;
      const z = bz + dz;
      if (isGate(x, z)) continue;
      const top = topAt(x, z, dx, dz);
      // Up to four over the floor: the test world's home sits on a slope (trial 12).
      if (top > by + 4) return no(`the ground beside ${x}, ${z} is a bank: the wall wants flatter ground`);
      const base = groundTop(x, z);
      if (base < by - 2) return no(`the ground drops away at ${x}, ${z}: the wall wants flatter ground`);
      for (let y = by - 1; y <= top; y++) {
        const id = idAt(loc(x, y, z));
        if (STATIONS.test(bare(id))) return no(`its ${bare(id)} stands where the wall goes`);
      }
      const col = [];
      for (let y = base + 1; y <= top; y++) {
        const l = loc(x, y, z);
        if (wet(l)) return no(`water or lava at ${x}, ${y}, ${z} where the wall goes`);
        const id = idAt(l);
        if (open(l)) col.push(l);
        else if (!wallSolid(id)) return no(`a ${bare(id) || "block"} at ${x}, ${y}, ${z} where the wall goes`);
      }
      for (const at of col) {
        const from = [...stands].sort((a, b) => Math.hypot(a.x - at.x, a.z - at.z) - Math.hypot(b.x - at.x, b.z - at.z))[0];
        if (Math.hypot(from.x - at.x, from.z - at.z) > WALL_STAND_REACH) return no(`no room inside the wall to build ${x}, ${z} from`);
        fill.push({ at, from });
      }
    }
  }
  // Round the ring, each column bottom up: the bot walks along the inside as it builds.
  const turn = (l) => Math.atan2(l.at.z - bz, l.at.x - bx);
  fill.sort((a, b) => turn(a) - turn(b) || a.at.y - b.at.y);
  return { fill, gate: gateSpots, gateIn, gateOut };
};

/** Whether `loc` is in the wall's gate or the column inside it, which nothing else may
 * take: a table there and the gate can't be shut, a furnace in it and it can't be opened. */
export const inGateway = (wall, loc) => Boolean(wall) && [...wall.gate, wall.gateIn].some((g) => g.x === loc.x && g.z === loc.z);

/** The way back: every spot stood at, newest first, ending where the mine began, with
 * the branches' out-and-back left out (they end where they started). */
export const stripHome = (start, moves, done) => {
  const spots = [{ x: Math.floor(start.x), y: Math.floor(start.y), z: Math.floor(start.z) }];
  for (const m of moves.slice(0, done)) {
    const k = `${m.to.x},${m.to.y},${m.to.z}`;
    const at = spots.findIndex((p) => `${p.x},${p.y},${p.z}` === k);
    if (at >= 0) spots.length = at + 1;
    else spots.push(m.to);
  }
  return spots.reverse().slice(1);
};

/** The digging's deadline: a step and each block's allowance per move, capped. The way
 * home has its own. */
export const stripTicks = (moves) =>
  Math.min(STRIP_MAX_TICKS, moves.reduce((t, m) => t + STRIP_MOVE_TICKS + m.dig.length * STRIP_BLOCK_TICKS, 0));
/** The way home's own allowance, from when it starts: a step each, and a margin. */
export const homeTicks = (spots) => (spots + 4) * STRIP_MOVE_TICKS;

// ---- the camera's view (§B3) ----------------------------------------------------------
// A box of blocks around the bot, leaning toward its facing, read a few layers a tick and
// sent as a palette and one run string over a few `view` lines. The backend draws it.

export const LOOK_DEFAULT = { ahead: 32, behind: 8, side: 12, up: 10, down: 6 };
const LOOK_RANGE = { ahead: [4, 48], behind: [0, 8], side: [2, 16], up: [2, 12], down: [2, 12] };
export const LOOK_BLOCKS_MAX = 25_600;
export const LOOK_READS_PER_TICK = 1024;
export const VIEW_PART_MAX = 1700;
export const VIEW_PARTS_MAX = 32;
export const VIEW_ENTITIES_MAX = 32;
// Palette characters: printable ASCII that is no base36 digit (lengths are lowercase
// base36), and nothing JSON escapes.
export const PAL = [...Array(95)].map((_, i) => String.fromCharCode(32 + i)).filter((c) => !/[0-9a-z"\\]/.test(c)).join("");
export const OTHER = "other";

/** A look's box sizes, each in its range, the whole at most LOOK_BLOCKS_MAX. */
export const lookArgs = (raw) => {
  const out = {};
  for (const [k, [lo, hi]] of Object.entries(LOOK_RANGE)) out[k] = whole(raw[k] ?? LOOK_DEFAULT[k], k, lo, hi);
  const [sx, sy, sz] = [out.ahead + out.behind + 1, out.up + out.down + 1, 2 * out.side + 1];
  if (sx * sy * sz > LOOK_BLOCKS_MAX) throw new Error(`a look is at most ${LOOK_BLOCKS_MAX} blocks`);
  return out;
};

/** The look's box from the bot's feet and view direction: `ahead` blocks along the
 * nearest compass axis it faces, `behind` back, `side` to each side. */
export const lookBox = (pos, dir, a) => {
  const fx = Math.floor(pos.x);
  const fy = feetY(pos.y);
  const fz = Math.floor(pos.z);
  const alongX = Math.abs(dir.x) >= Math.abs(dir.z);
  const sign = (alongX ? dir.x : dir.z) >= 0 ? 1 : -1;
  const [lo, hi] = sign > 0 ? [-a.behind, a.ahead] : [-a.ahead, a.behind];
  const y0 = fy - a.down;
  const sy = a.up + a.down + 1;
  if (alongX) return { o: [fx + lo, y0, fz - a.side], s: [hi - lo + 1, sy, 2 * a.side + 1] };
  return { o: [fx - a.side, y0, fz + lo], s: [2 * a.side + 1, sy, hi - lo + 1] };
};

/** Block ids in y, z, x order as a palette and one run string: the commonest ids get a
 * character each, the rest go out as `other`. */
export const encodeRuns = (ids) => {
  const n = new Map();
  for (const id of ids) n.set(id, (n.get(id) ?? 0) + 1);
  const ranked = [...n.keys()].sort((a, b) => n.get(b) - n.get(a));
  const p = ranked.length <= PAL.length ? ranked : [...ranked.slice(0, PAL.length - 1), OTHER];
  const at = new Map(p.map((id, i) => [id, i]));
  const other = at.get(OTHER);
  let r = "";
  for (let i = 0; i < ids.length; ) {
    const c = at.get(ids[i]) ?? other;
    let j = i + 1;
    while (j < ids.length && (at.get(ids[j]) ?? other) === c) j++;
    r += PAL[c] + (j - i > 1 ? (j - i).toString(36) : "");
    i = j;
  }
  return { p, r };
};

/** The view's JSON cut into parts that each stay under VIEW_PART_MAX once escaped in
 * their line, or null when it takes more than VIEW_PARTS_MAX. */
export const viewParts = (text, max = VIEW_PART_MAX) => {
  const parts = [];
  let cur = "";
  let len = 0;
  for (const ch of text) {
    const w = ch === '"' || ch === "\\" ? 2 : 1;
    if (len + w > max) {
      parts.push(cur);
      cur = "";
      len = 0;
    }
    cur += ch;
    len += w;
  }
  if (cur) parts.push(cur);
  return parts.length > VIEW_PARTS_MAX ? null : parts;
};

/** Which tool breaks a block best, and the least tier that gets its drop. */
const toolFor = (id) => {
  if (LOGS.includes(id)) return { kind: "axe", tier: 0 };
  if (LEAVES.test(id)) return { kind: "hoe", tier: 0 };
  if (["dirt", "grass_block", "coarse_dirt", "podzol", "sand", "red_sand", "gravel", "clay", "mud", "muddy_mangrove_roots", "moss_block", "rooted_dirt", "mycelium"].includes(id)) {
    return { kind: "shovel", tier: 0 };
  }
  if (id === "mangrove_roots") return { kind: "axe", tier: 0 };
  if (/(^|_)(iron|copper|lapis)_ore$/.test(id)) return { kind: "pickaxe", tier: 2 };
  if (/(^|_)(gold|diamond|redstone|emerald)_ore$/.test(id) && id !== "nether_gold_ore") return { kind: "pickaxe", tier: 3 };
  return { kind: "pickaxe", tier: 1 };
};
const TIERS = { wooden: 1, golden: 1, stone: 2, iron: 3, diamond: 4, netherite: 5 };
const TIER_NAME = { 1: "wooden", 2: "stone", 3: "iron" };

/** Why the bot may not collect this block, or null if it may. */
export const collectRefusal = (id) => {
  if (!NATURAL.has(id)) return `${id} isn't a natural block the bot may take`;
  return null;
};

/** The best tool in the inventory for a block: { slot } (slot -1 for bare hands), or
 * { missing } naming the least tool that gets its drop. `items` is [{slot, typeId}]. */
export const bestTool = (id, items) => {
  const need = toolFor(id);
  let best = { slot: -1, tier: 0 };
  for (const it of items) {
    const m = /^([a-z]+)_(pickaxe|axe|shovel|hoe)$/.exec(bare(it.typeId));
    if (!m || m[2] !== need.kind) continue;
    const tier = TIERS[m[1]] ?? 0;
    if (tier > best.tier) best = { slot: it.slot, tier };
  }
  if (best.tier < need.tier) return { missing: `${TIER_NAME[need.tier]}_${need.kind}` };
  return { slot: best.slot };
};

/** What breaking the block leaves to pick up (as Bedrock's loot tables, without tools
 * enchanted with silk touch, which the bot never makes). */
export const dropOf = (id) =>
  ({
    stone: "cobblestone", deepslate: "cobbled_deepslate", grass_block: "dirt", podzol: "dirt",
    coal_ore: "coal", deepslate_coal_ore: "coal", iron_ore: "raw_iron", deepslate_iron_ore: "raw_iron",
    copper_ore: "raw_copper", deepslate_copper_ore: "raw_copper", gold_ore: "raw_gold",
    deepslate_gold_ore: "raw_gold", diamond_ore: "diamond", deepslate_diamond_ore: "diamond",
    redstone_ore: "redstone", deepslate_redstone_ore: "redstone", lapis_ore: "lapis_lazuli",
    deepslate_lapis_ore: "lapis_lazuli", emerald_ore: "emerald", deepslate_emerald_ore: "emerald",
    clay: "clay_ball", nether_gold_ore: "gold_nugget", quartz_ore: "quartz",
  })[id] ?? (LEAVES.test(id) ? null : id);

const dimOf = (p) => p.dim ?? "minecraft:overworld";

/** Whether a block is within PROTECT_RADIUS of any protected point in its dimension. */
export const isProtected = (loc, points) =>
  points.some((p) => {
    if (dimOf(p) !== dimOf(loc)) return false;
    const dy = p.y === undefined || p.y === null ? 0 : p.y - loc.y;
    return Math.hypot(p.x - loc.x, dy, p.z - loc.z) <= PROTECT_RADIUS;
  });

/** Whether a spot is inside the window the protected set covers: same dimension, and
 * within WINDOW of its center on x and z (the backend's own square). */
export const inWindow = (center, loc) =>
  Boolean(center) &&
  dimOf(center) === dimOf(loc) &&
  Math.max(Math.abs(loc.x - center.x), Math.abs(loc.z - center.z)) <= WINDOW;

/** The unprotected `hits` (block locations) that weren't given up on, within
 * COLLECT_RANGE of where the collect began (`origin`, so a chain of breaks can't wander
 * off) and inside the protected set's window, nearest to the bot (`here`) first, at most
 * CANDIDATES of them: the driver checks each for reach. */
export const candidates = ({ origin, here, center }, hits, points, skip) =>
  [...hits]
    .filter((h) => {
      const loc = { ...h, dim: origin.dim };
      return (
        !skip.has(`${h.x},${h.y},${h.z}`) &&
        dist(origin, h) <= COLLECT_RANGE &&
        inWindow(center, loc) &&
        !isProtected(loc, points)
      );
    })
    .sort((a, b) => dist(here, a) - dist(here, b))
    .slice(0, CANDIDATES);

/** Whether a block can be broken from a spot whose standing height is `standY`: in the
 * reach band, with at least one face open to the air (a buried ore needs digging to). */
export const reachable = (block, standY, faces) =>
  standY !== null &&
  block.y - standY >= -REACH_BELOW &&
  block.y - standY <= REACH_ABOVE &&
  faces.some((id) => isAir(id));

export const FACES = [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]];

/** Where to stand to break a block: the bot's own side of it. */
export const standBy = (from, loc) => {
  let dx = from.x - (loc.x + 0.5);
  let dz = from.z - (loc.z + 0.5);
  // Standing in the block's own column (where a trunk's lower logs were): step east.
  if (Math.hypot(dx, dz) < 0.5) [dx, dz] = [1, 0];
  const d = Math.hypot(dx, dz);
  return { x: loc.x + 0.5 + (dx / d) * 1.5, z: loc.z + 0.5 + (dz / d) * 1.5 };
};

// ---- crafting -------------------------------------------------------------------------

// Our own early-game table (§B1): a group name stands for any of its ids.
const WOOLS = [
  "white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray", "light_gray", "cyan", "purple", "blue",
  "brown", "green", "red", "black",
].map((c) => `${c}_wool`);
const GROUPS = {
  planks: PLANKS, cobble: ["cobblestone", "cobbled_deepslate", "blackstone"], coal: ["coal", "charcoal"], wool: WOOLS,
};
const tools = (material, group) => ({
  [`${material}_pickaxe`]: { out: 1, grid: 3, needs: [[group, 3], ["stick", 2]] },
  [`${material}_axe`]: { out: 1, grid: 3, needs: [[group, 3], ["stick", 2]] },
  [`${material}_shovel`]: { out: 1, grid: 3, needs: [[group, 1], ["stick", 2]] },
  [`${material}_sword`]: { out: 1, grid: 3, needs: [[group, 2], ["stick", 1]] },
  [`${material}_hoe`]: { out: 1, grid: 3, needs: [[group, 2], ["stick", 2]] },
});
export const RECIPES = {
  ...Object.fromEntries(WOODS.map((w) => [`${w}_planks`, { out: 4, grid: 2, needs: [[`${w}_log`, 1]] }])),
  stick: { out: 4, grid: 2, needs: [["planks", 2]] },
  crafting_table: { out: 1, grid: 2, needs: [["planks", 4]] },
  ...tools("wooden", "planks"),
  ...tools("stone", "cobble"),
  ...tools("iron", "iron_ingot"),
  // Bedrock's white bed is plain `bed`; any wool makes it here.
  bed: { out: 1, grid: 3, needs: [["wool", 3], ["planks", 3]] },
  shears: { out: 1, grid: 2, needs: [["iron_ingot", 2]] },
  iron_helmet: { out: 1, grid: 3, needs: [["iron_ingot", 5]] },
  iron_chestplate: { out: 1, grid: 3, needs: [["iron_ingot", 8]] },
  iron_leggings: { out: 1, grid: 3, needs: [["iron_ingot", 7]] },
  iron_boots: { out: 1, grid: 3, needs: [["iron_ingot", 4]] },
  furnace: { out: 1, grid: 3, needs: [["cobble", 8]] },
  torch: { out: 4, grid: 2, needs: [["stick", 1], ["coal", 1]] },
  chest: { out: 1, grid: 3, needs: [["planks", 8]] },
  bread: { out: 1, grid: 3, needs: [["wheat", 3]] },
};

/** `planks` on its own means whichever logs the bot has most of. */
const resolveItem = (item, have) => {
  if (item !== "planks") return item;
  const log = LOGS.filter((l) => (have.get(l) ?? 0) > 0).sort((a, b) => have.get(b) - have.get(a))[0];
  return log ? log.replace(/_log$/, "_planks") : "oak_planks";
};

/** A craft as a plan: { item, crafts, grid, take: [[id, n]], give: [id, n] }, or
 * { missing: [{ need, n, have }] }, or { unknown }. `have` maps bare ids to counts. */
export const planCraft = (rawItem, wanted, have) => {
  const item = resolveItem(rawItem, have);
  const r = RECIPES[item];
  if (!r) return { unknown: item };
  const crafts = Math.ceil(wanted / r.out);
  const take = [];
  const missing = [];
  for (const [need, per] of r.needs) {
    let n = per * crafts;
    const ids = GROUPS[need] ?? [need];
    const owned = ids.reduce((s, id) => s + (have.get(id) ?? 0), 0);
    if (owned < n) {
      missing.push({ need, n, have: owned });
      continue;
    }
    for (const id of [...ids].sort((a, b) => (have.get(b) ?? 0) - (have.get(a) ?? 0))) {
      const k = Math.min(n, have.get(id) ?? 0);
      if (k > 0) take.push([id, k]);
      n -= k;
    }
  }
  if (missing.length) return { item, missing };
  return { item, crafts, grid: r.grid, take, give: [item, crafts * r.out] };
};

/** The crafts that arm a bot with no weapon: a wooden sword, from the planks and sticks
 * it carries, or the sticks made from planks, or the planks from a log; the fewest steps
 * first, so it spends as little of what the goal gathered as it can. Null when it can't. */
export const armPlan = (have) => {
  for (const steps of [["wooden_sword"], ["stick", "wooden_sword"], ["planks", "wooden_sword"], ["planks", "stick", "wooden_sword"]]) {
    const left = new Map(have);
    const plans = [];
    for (const item of steps) {
      const p = planCraft(item, 1, left);
      if (!p.give) break;
      for (const [id, n] of p.take) left.set(id, (left.get(id) ?? 0) - n);
      left.set(p.give[0], (left.get(p.give[0]) ?? 0) + p.give[1]);
      plans.push(p);
    }
    if (plans.length === steps.length) return plans;
  }
  return null;
};

// ---- smelting ------------------------------------------------------------------------

const MEATS = ["beef", "porkchop", "chicken", "mutton", "rabbit", "cod", "salmon"];
// Our own small table (§B1b): input -> output.
export const SMELTS = {
  iron_ore: "iron_ingot", deepslate_iron_ore: "iron_ingot", raw_iron: "iron_ingot",
  gold_ore: "gold_ingot", deepslate_gold_ore: "gold_ingot", raw_gold: "gold_ingot",
  copper_ore: "copper_ingot", deepslate_copper_ore: "copper_ingot", raw_copper: "copper_ingot",
  sand: "glass", red_sand: "glass", cobblestone: "stone",
  ...Object.fromEntries(LOGS.map((l) => [l, "charcoal"])),
  ...Object.fromEntries(MEATS.map((m) => [m, `cooked_${m}`])),
};
// Fuel, best first, with the items each one smelts.
export const FUELS = [
  [["coal"], 8], [["charcoal"], 8], [PLANKS, 1.5], [LOGS, 1.5], [["stick"], 0.5],
];
// One container slot.
const SLOT_MAX = 64;

/** A smelt as a plan: { input, output, count, fuel, fuelN, covers }, or { unknown },
 * { missing: [{ need, n, have }] } or { nofuel }. `item` is an input, or an output whose
 * input the bot has most of. Fuel is one kind (a furnace's fuel slot holds one): the best
 * that covers the whole count, else the one that covers most. */
export const planSmelt = (item, wanted, have) => {
  let input = item;
  if (!SMELTS[item]) {
    const inputs = Object.keys(SMELTS).filter((k) => SMELTS[k] === item);
    if (!inputs.length) return { unknown: item };
    input = [...inputs].sort((a, b) => (have.get(b) ?? 0) - (have.get(a) ?? 0))[0];
  }
  const owned = have.get(input) ?? 0;
  if (owned < wanted) return { missing: [{ need: input, n: wanted, have: owned }] };
  const left = new Map(have);
  left.set(input, owned - wanted);
  let full;
  let most;
  for (const [ids, per] of FUELS) {
    for (const id of [...ids].sort((a, b) => (left.get(b) ?? 0) - (left.get(a) ?? 0))) {
      const avail = Math.min(left.get(id) ?? 0, SLOT_MAX);
      if (!avail) continue;
      const need = Math.ceil(wanted / per);
      if (!full && need <= avail) full = { fuel: id, fuelN: need, covers: wanted };
      const covers = Math.min(wanted, Math.floor(avail * per));
      if (!most || covers > most.covers) most = { fuel: id, fuelN: avail, covers };
    }
  }
  const fuel = full ?? most;
  if (!fuel || fuel.covers < 1) return { nofuel: true, input };
  return { input, output: SMELTS[input], count: wanted, ...fuel };
};

/** How long a smelt of `n` items may take, in ticks. */
export const smeltTicks = (n) => Math.min(n * SMELT_S_PER_ITEM + SMELT_SLACK_S, SMELT_MAX_S) * TPS;

/** How a smelt ends this step, or null while it goes on: { status, outcome }. `s` holds
 * `made` (output taken so far), `target`, `inputLeft`, `outputLeft` (output the inventory
 * had no room for), `fuelLeft`, `stallTicks` (since the furnace last cooked one) and `elapsed`. */
export const smeltStep = (s) => {
  if (s.made >= s.target) return { status: "done", outcome: "smelted" };
  if (s.inputLeft === 0) {
    const outcome = s.outputLeft > 0 ? "inventory full; output left in the furnace" : "the input is gone";
    return { status: s.made > 0 ? "done" : "failed", outcome };
  }
  if (s.fuelLeft === 0 && s.stallTicks >= SMELT_STALL_TICKS) {
    return { status: s.made > 0 ? "done" : "failed", outcome: "out of fuel" };
  }
  if (s.elapsed >= smeltTicks(s.target)) return { status: s.made > 0 ? "done" : "failed", outcome: "timeout" };
  return null;
};

// ---- fighting -------------------------------------------------------------------------

// Hostile mobs only (§B1b): the one list both the attack verb and the defend reflex use.
export const ATTACKABLE = new Set([
  "zombie", "zombie_villager", "zombie_villager_v2", "husk", "drowned", "skeleton", "stray",
  "spider", "cave_spider", "creeper", "slime", "magma_cube", "witch", "phantom", "pillager",
  "vindicator", "silverfish", "endermite", "hoglin", "zoglin", "blaze", "ghast",
  "wither_skeleton", "piglin_brute",
]);
const NEVER_ATTACK = /^(player|villager|villager_v2|wandering_trader)$/;
// Mobs that hurt from range: a hit from one past sword reach, or a fight with one not won,
// is being shot at (the routine's shot hole), read only this long after.
export const SHOOTERS = new Set(["skeleton", "stray", "bogged", "pillager", "witch", "blaze", "ghast", "piglin"]);
export const SHOT_FRESH_TICKS = 30 * TPS;
// The listed mobs that hurt from up close, never from range.
export const CLOSE_RANGE = new Set([
  "zombie", "zombie_villager", "zombie_villager_v2", "husk", "drowned", "spider", "cave_spider",
  "slime", "magma_cube", "silverfish", "endermite",
]);

/** Why the bot may not shear this entity, or null if it may. `e` is { typeId, nameTag,
 * tamed, sheared, baby }: a grown, unsheared sheep that no one named. */
export const SHORN = "that sheep is already sheared";
export const shearRefusal = (e) => {
  if (bare(e.typeId) !== "sheep") return "the bot shears only sheep";
  if (e.nameTag) return "the bot never shears a sheep with a name tag";
  if (e.tamed) return "the bot never shears a tamed animal";
  if (e.baby) return "a lamb can't be sheared";
  if (e.sheared) return SHORN;
  return null;
};

/** Why the bot may not attack this entity, or null if it may. `e` is { typeId, nameTag,
 * tamed, isBot }: never the bot, a player, a villager, a named mob or a tamed animal. */
export const targetRefusal = (e) => {
  const type = bare(e.typeId);
  if (e.isBot) return "the bot never attacks itself";
  if (NEVER_ATTACK.test(type)) return `the bot never attacks a ${type.replace(/_v2$/, "").replace(/_/g, " ")}`;
  if (e.nameTag) return "the bot never attacks a mob with a name tag";
  if (e.tamed) return "the bot never attacks a tamed animal";
  if (!ATTACKABLE.has(type)) return `${type} isn't a hostile mob on the bot's list`;
  return null;
};

/** The best weapon in the inventory, as { slot, kind }: a sword, else an axe. */
export const bestWeapon = (items) => {
  let best;
  for (const it of items) {
    const m = /^([a-z]+)_(sword|axe)$/.exec(bare(it.typeId));
    if (!m) continue;
    const rank = (m[2] === "sword" ? 10 : 0) + (TIERS[m[1]] ?? 0);
    if (!best || rank > best.rank) best = { slot: it.slot, kind: m[2], rank };
  }
  return best && { slot: best.slot, kind: best.kind };
};

// How far over the bot's head rock counts as underground, and what rock is: the natural
// ground a mine is cut in, never a roof, glass, a canopy or snow.
export const ROCK_ABOVE = 3;
const ROCK = /(^|_)(stone|cobblestone|deepslate|dirt|gravel|tuff|granite|diorite|andesite|calcite|clay|sandstone|netherrack|basalt|blackstone|ore)$/;
export const isRock = (id) => typeof id === "string" && ROCK.test(bare(id)) && !/(brick|slab|stairs|wall|button|pressure_plate)/.test(id);

/** What a fight holds: a weapon, else a pickaxe or shovel (a stone pickaxe hits for 3 to a
 * hand's 1), best tier first. */
export const bestMelee = (items) => {
  const weapon = bestWeapon(items);
  if (weapon) return weapon;
  let best;
  for (const it of items) {
    const m = /^([a-z]+)_(pickaxe|shovel)$/.exec(bare(it.typeId));
    if (!m) continue;
    const rank = (m[2] === "pickaxe" ? 10 : 0) + (TIERS[m[1]] ?? 0);
    if (!best || rank > best.rank) best = { slot: it.slot, kind: m[2], rank };
  }
  return best && { slot: best.slot, kind: best.kind };
};

/** Why an `attack {mob}` may not start, or null: the target rules, and a creeper only with
 * a sword (it explodes; a sword kills it before the fuse runs out). */
export const attackRefusal = (mob, weapon) => {
  const why = targetRefusal({ typeId: mob });
  if (why) return why;
  if (bare(mob) === "creeper" && weapon?.kind !== "sword") return "the bot attacks a creeper only with a sword";
  return null;
};

/** How a fight ends this step, or null while it goes on. Only a death the game reported
 * (or a valid handle at 0 health) is a kill: a handle that just went invalid is a mob that
 * despawned or whose chunk unloaded, and reads as lost. */
export const fightStep = ({ alive, dead, d, health, elapsed }) => {
  if (dead) return { status: "done", outcome: "killed" };
  if (!alive) return { status: "failed", outcome: "lost" };
  if (d > ATTACK_LOST) return { status: "failed", outcome: "lost" };
  if (health < LOW_HEALTH) return { status: "failed", outcome: "health low" };
  if (elapsed >= ATTACK_MAX_S * TPS) return { status: "failed", outcome: "timeout" };
  return null;
};

/** How a follow ends this step, or null while it goes on. */
export const followStep = ({ here, d, elapsed }) => {
  if (!here) return { status: "done", outcome: "the player left" };
  if (d > FOLLOW_LOST) return { status: "failed", outcome: "lost" };
  if (elapsed >= FOLLOW_MAX_S * TPS) return { status: "done", outcome: "timeout" };
  return null;
};

// ---- placing --------------------------------------------------------------------------

// Never placed or used (§B1): fire, explosives and anything that pours.
// Items that aren't blocks to put down are refused too: tools, shears, bone meal, a brush
// and spawn eggs would each do something other than place a block.
const NEVER_PLACE = /^(lava|fire|soul_fire|tnt|tnt_minecart|flint_and_steel|fire_charge|end_crystal|respawn_anchor|shears|bone_meal|brush|bow|crossbow|trident|mace|fishing_rod|ender_pearl|ender_eye|potion|splash_potion|lingering_potion|egg|snowball)$|bucket$|_(pickaxe|axe|shovel|hoe|sword)$|_spawn_egg$/;
// Never clicked on, unless the bot placed it itself.
const NEVER_TOUCH = /(door|trapdoor|fence_gate|lever|button|pressure_plate|chest|barrel|shulker_box|furnace|smoker|hopper|dispenser|dropper|crafter|bed|anvil|lectern|brewing_stand|beacon|enchanting_table|ender_chest|jukebox|note_block|repeater|comparator|daylight_detector)$/;

export const placeRefusal = (id) => (NEVER_PLACE.test(id) ? `the bot never places ${id}` : null);

/** Why the bot may not use an item on this block, or null: it never touches a door, a
 * lever, a button, a trapdoor or a container it didn't place. */
export const touchRefusal = (id, placedByBot) => {
  if (AIRS.has(bare(id)) || /water|lava/.test(bare(id))) return "nothing solid under that spot";
  if (NEVER_TOUCH.test(bare(id)) && !placedByBot) return `the bot never uses an item on a ${bare(id)} it didn't place`;
  return null;
};

export const isAir = (id) => AIRS.has(bare(id));

// ---- the spots the bot placed ---------------------------------------------------------

// What the record keeps of a block the bot placed: [x, y, z, dim, typeId]. The only
// doors, chests and furnaces it may use (§B1 "No griefing"), so a spot is believed only in
// its own dimension and only while the same kind of block stands there.
const DIM_IDS = new Set(DIMS);
const isPlaced = (e) =>
  Array.isArray(e) && e.length === 5 && e.slice(0, 3).every(Number.isInteger) && DIM_IDS.has(e[3]) &&
  typeof e[4] === "string" && ITEM.test(e[4]);

export const placedEntry = (spot, dim, typeId) => [spot.x, spot.y, spot.z, dim, bare(typeId)];

/** The record's entries. One from before B1b, a bare [x, y, z], says nothing about its
 * dimension or block, so it counts for nothing. */
export const parsePlaced = (raw) => {
  try {
    const v = JSON.parse(raw ?? "[]");
    return Array.isArray(v) ? v.filter(isPlaced) : [];
  } catch {
    return [];
  }
};

/** A lit furnace is still the furnace the bot placed. */
export const sameKind = (a, b) => bare(a).replace(/^lit_/, "") === bare(b).replace(/^lit_/, "");

export const isFurnace = (id) => /^(lit_)?furnace$/.test(bare(id));
export const isChest = (id) => bare(id ?? "") === "chest";
export const isWool = (id) => WOOLS.includes(bare(id));
export const isBed = (id) => /(^|_)bed$/.test(bare(id));
// A straw bed (26.3) skips a night and breaks on waking, and sets no respawn point: slept
// in away from home, never a home.
export const isStrawBed = (id) => bare(id) === "straw_bed";
export const isHomeBed = (id) => isBed(id) && !isStrawBed(id);

// ---- the kit and the chests (B2b) -----------------------------------------------------

const KIT_TOOLS = ["pickaxe", "axe", "shovel", "sword"];
// What the routine's armor work reads in the observation, often a single item: a trim
// that dropped the bag's only furnace had it make another.
const ARMOR_MAKING = new Set(["crafting_table", "furnace", "iron_ingot", "raw_iron", "coal", "charcoal"]);
// A pickaxe's sticks too: a lone log trimmed away would be fetched again and again.
const MAKING = (id) => ARMOR_MAKING.has(id) || id === "stick" || /_(log|planks)$/.test(id);
const isTool = (id) => KIT_TOOLS.some((k) => bare(id).endsWith(`_${k}`)) || bare(id) === "shears";

/** The slots the bot keeps on a deposit of all but its kit: the best of each tool kind,
 * its food and torches. `items` is [{slot, typeId}]. */
export const kitSlots = (items) => {
  const keep = new Set();
  const best = {};
  for (const it of items) {
    const id = bare(it.typeId);
    if (FOOD[id] !== undefined || id === "torch") keep.add(it.slot);
    const m = /^([a-z]+)_(pickaxe|axe|shovel|sword)$/.exec(id);
    if (!m) continue;
    const rank = TIERS[m[1]] ?? 0;
    if (!best[m[2]] || rank > best[m[2]].rank) best[m[2]] = { slot: it.slot, rank };
  }
  for (const k of KIT_TOOLS) if (best[k]) keep.add(best[k].slot);
  // A table and a furnace not yet placed, for the morning's armor work at home.
  for (const id of ["crafting_table", "furnace"]) {
    const it = items.find((i) => bare(i.typeId) === id);
    if (it) keep.add(it.slot);
  }
  return keep;
};

// What a mine digs up by the hundred: thrown away once the chest is full, never anything
// else, and never the last RUBBLE_KEEP of cobblestone, which walls, furnaces and pickaxes
// take. Trial 28 (2027-01-01) stopped at once with its one chest full of it.
export const RUBBLE = new Set(["cobblestone", "cobbled_deepslate", "dirt", "coarse_dirt", "stone", "deepslate", "tuff", "granite", "diorite", "andesite", "gravel", "netherrack", "calcite"]);
export const RUBBLE_KEEP = 128;
export const isRubble = (id) => RUBBLE.has(bare(id ?? ""));

/** The chest slot to throw out for room, or -1: rubble, the smallest stack first, keeping
 * RUBBLE_KEEP of cobblestone. `items` is the chest's [{slot, typeId, amount}]. */
export const rubbleSlot = (items) => {
  const cobble = items.filter((it) => bare(it.typeId) === "cobblestone").reduce((n, it) => n + it.amount, 0);
  const out = items
    .filter((it) => isRubble(it.typeId) && (bare(it.typeId) !== "cobblestone" || cobble - it.amount >= RUBBLE_KEEP))
    .sort((a, b) => a.amount - b.amount)[0];
  return out ? out.slot : -1;
};

/** The slots a deposit moves: every slot of the listed ids, or all but the kit. */
export const depositSlots = (items, what) => {
  if (what === "all_but_kit") {
    const keep = kitSlots(items);
    return items.filter((it) => !keep.has(it.slot)).map((it) => it.slot);
  }
  const ids = new Set(what);
  return items.filter((it) => ids.has(bare(it.typeId))).map((it) => it.slot);
};

// ---- armor ---------------------------------------------------------------------------

export const ARMOR_SLOTS = ["Head", "Chest", "Legs", "Feet"];
const ARMOR_PIECES = { helmet: "Head", chestplate: "Chest", leggings: "Legs", boots: "Feet" };
const ARMOR_TIERS = { leather: 1, golden: 2, chainmail: 3, iron: 4, diamond: 5, netherite: 6 };

/** A piece of armor's slot and tier, or null for anything else (a turtle shell, an elytra:
 * worn for more than protection, so never put on by the bot). */
export const armorOf = (id) => {
  const m = /^([a-z]+)_(helmet|chestplate|leggings|boots)$/.exec(bare(id ?? ""));
  if (!m || !ARMOR_TIERS[m[1]]) return null;
  return { slot: ARMOR_PIECES[m[2]], tier: ARMOR_TIERS[m[1]] };
};

/** What to put on: for each armor slot, the best piece carried that beats the one worn.
 * `items` is [{slot, typeId}]; `worn` maps an armor slot to the id worn there. Answers
 * [{ slot: "Head", from: inventory slot }]. */
export const armorToWear = (items, worn) => {
  const out = [];
  for (const slot of ARMOR_SLOTS) {
    // Something worn there that isn't armor (an elytra, a pumpkin) was put on for a reason.
    if (worn?.[slot] && !armorOf(worn[slot])) continue;
    let best = armorOf(worn?.[slot])?.tier ?? 0;
    let from;
    for (const it of items) {
      const a = armorOf(it.typeId);
      if (a?.slot === slot && a.tier > best) {
        best = a.tier;
        from = it.slot;
      }
    }
    if (from !== undefined) out.push({ slot, from });
  }
  return out;
};

export const placedAt = (entries, loc, dim) =>
  entries.find((e) => e[0] === loc.x && e[1] === loc.y && e[2] === loc.z && e[3] === dim);

export const withoutSpot = (entries, loc, dim) => entries.filter((e) => e !== placedAt(entries, loc, dim));

/** The entries still true: in `dim`, those whose block (`idAt(entry)`, undefined when it
 * can't be read) is the kind recorded. Another dimension's can't be read here, so stay. */
export const stillPlaced = (entries, dim, idAt) =>
  entries.filter((e) => {
    if (e[3] !== dim) return true;
    const now = idAt(e);
    return now === undefined || sameKind(now, e[4]);
  });

/** A spot a block can go into: air, or ground cover the placement replaces. */
export const isOpen = (id) => AIRS.has(bare(id)) || COVER.has(bare(id));

export const isCover = (id) => COVER.has(bare(id));

const CARDINAL = [
  { name: "south", dx: 0, dz: 1 },
  { name: "west", dx: -1, dz: 0 },
  { name: "north", dx: 0, dz: -1 },
  { name: "east", dx: 1, dz: 0 },
];

/** The way a view direction mostly points. */
export const facing = (view) => {
  if (Math.abs(view.x) > Math.abs(view.z)) return view.x > 0 ? CARDINAL[3] : CARDINAL[1];
  return view.z > 0 ? CARDINAL[0] : CARDINAL[2];
};

/** The blocks to place into, best first: ahead of the bot and then its right, left and
 * behind, or one given spot next to it. */
export const placeSpot = (pos, view, at) => {
  const here = { x: Math.floor(pos.x), y: feetY(pos.y), z: Math.floor(pos.z) };
  if (at === "ahead") {
    const i = CARDINAL.indexOf(facing(view));
    const round = [0, 1, 3, 2].map((k) => CARDINAL[(i + k) % 4]);
    // Then a step down, the same way round: trial 57 (2027-01-01, a new world) stood on
    // the top of a slope by its new bed, with open air under every spot at its level.
    const spots = [0, -1].flatMap((dy) => round.map((f) => ({ x: here.x + f.dx, y: here.y + dy, z: here.z + f.dz })));
    return { spot: spots[0], spots };
  }
  const spot = { x: Math.floor(at.x), y: Math.floor(at.y), z: Math.floor(at.z) };
  if (dist({ x: pos.x, y: pos.y, z: pos.z }, { x: spot.x + 0.5, y: spot.y, z: spot.z + 0.5 }) > PLACE_REACH) {
    return { why: "that spot isn't next to the bot" };
  }
  if (spot.x === here.x && spot.z === here.z && (spot.y === here.y || spot.y === here.y + 1)) {
    return { why: "the bot is standing there" };
  }
  return { spot, spots: [spot] };
};

// ---- food and reflexes ----------------------------------------------------------------

// Hunger each food gives back; foods that can poison or sicken are left out on purpose.
export const FOOD = {
  golden_carrot: 6, cooked_beef: 8, cooked_porkchop: 8, rabbit_stew: 10, mushroom_stew: 6,
  beetroot_soup: 6, cooked_mutton: 6, cooked_salmon: 6, cooked_chicken: 6, bread: 5,
  baked_potato: 5, cooked_cod: 5, cooked_rabbit: 5, pumpkin_pie: 8, apple: 4, carrot: 3,
  beef: 3, porkchop: 3, mutton: 2, melon_slice: 2, sweet_berries: 2, cookie: 2, potato: 1,
  beetroot: 1, dried_kelp: 1, cod: 2, salmon: 2,
};

/** The food that gives back the most, as { slot, typeId }, or undefined. */
export const bestFood = (items) => {
  let best;
  for (const it of items) {
    const v = FOOD[bare(it.typeId)];
    if (v !== undefined && (!best || v > FOOD[bare(best.typeId)])) best = it;
  }
  return best;
};

// The tasks a reflex never cuts into: another reflex already on it, or a fight.
const FIGHTING = new Set(["attack", "defend", "strike"]);
const ESCAPING = new Set(["flee", "retreat"]);

/** Which reflex fires now, if any: getting away from a creeper first, then answering a mob
 * that hurt the bot (`hurt`: { type, d, ok } where ok is whether the attack rules allow
 * it), then eating. A fight with a creeper, which the bot starts only with a sword, isn't
 * fled. `underground`: rock overhead, where it fights with what it holds down to
 * LOW_HEALTH, as getting away down a tunnel one wide is no way out (trial 8, 2026-12-30:
 * a zombie followed it and killed it at y 29). */
export const reflex = ({ hunger, hasFood, creeper, running, hurt, health, armed, melee, sword, byBed, underground, fightingCreeper, quiet = new Set() }) => {
  // `quiet` holds the kinds that failed to start a moment ago: one failing never mutes another.
  if (creeper !== undefined && creeper <= CREEPER_NEAR && running !== "flee" && !fightingCreeper) {
    // With a sword and the health for a blast, fought: a flee only leads it on. Not by the
    // bed (`byBed`: within HOME_KEEP of it), where the blast takes the bed (trial 24,
    // 2026-12-31: one hit, and the creeper blew up the new bed beside the bot); there the
    // flee bends away from home, and the creeper that follows is fought out there.
    if (sword && health >= STRIKE_HEALTH && !byBed && !quiet.has("strike")) return "strike";
    if (!quiet.has("flee")) return "flee";
  }
  // A fight that can't start right now still leaves getting away.
  // A mob that fights up close is as fast as the bot and follows it: trial 9 (2026-12-31)
  // "got away" from zombies six times running and died to them four times. So one is
  // fought with what the bot holds, down to LOW_HEALTH; one that shoots is fought only
  // armed and well, as before, or underground. Bare-handed (no weapon, pickaxe or shovel:
  // `melee`) a zombie outlasts it, so on open ground it runs.
  const close = CLOSE_RANGE.has(bare(hurt?.type ?? "")) && (melee ?? armed);
  const fight = hurt?.ok && !quiet.has("defend") && (underground || close ? health >= LOW_HEALTH : armed && health >= DEFEND_HEALTH);
  const answer = fight ? "defend" : "retreat";
  if (
    !quiet.has(answer) && hurt && hurt.d <= DEFEND_NEAR && ATTACKABLE.has(bare(hurt.type)) && bare(hurt.type) !== "creeper" &&
    !FIGHTING.has(running) && !ESCAPING.has(running)
  ) {
    return answer;
  }
  if (
    !quiet.has("eat") && hunger !== undefined && hunger <= HUNGRY_AT && hasFood && running !== "eat" && running !== "sleep" &&
    !ESCAPING.has(running) && !FIGHTING.has(running)
  ) {
    return "eat";
  }
  return null;
};

// A creeper's blast takes what is near the bot, its own bed and chest too: a flee that
// would end this near home bends away from it (trial 19, 2026-12-31: a creeper followed it
// through six flees and blew up its bed).
export const HOME_KEEP = 10;

// A creeper fled from follows: trials 19 and 20 (2026-12-31) it followed the bot through six
// flees and blew up the bed. With a sword it is hit, then backed off from, until dead: each
// hit knocks it back, and a creeper whose target gets beyond 7 stops hissing. A blast it
// still sets off is taken from a few blocks out, so not under STRIKE_HEALTH.
export const STRIKE_HEALTH = 14;
export const STRIKE_OFF = 7;
export const STRIKE_OFF_TICKS = 40;
export const HOME_LEVEL = 4;
const FLEE_BENDS = [0, 45, -45, 90, -90];

/** A spot FLEE_TO blocks away from a creeper: straight away from it, or with `home` (a bed,
 * [x, y, z], near its level) up to 90 degrees off that, the first spot HOME_KEEP from it,
 * else straight. Never toward the creeper. */
export const fleeFrom = (pos, threat, home) => {
  const dx = pos.x - threat.x;
  const dz = pos.z - threat.z;
  const d = Math.hypot(dx, dz) || 1;
  const spot = (deg) => {
    const a = (deg * Math.PI) / 180;
    const ux = (dx / d) * Math.cos(a) - (dz / d) * Math.sin(a);
    const uz = (dx / d) * Math.sin(a) + (dz / d) * Math.cos(a);
    return { x: pos.x + ux * FLEE_TO, z: pos.z + uz * FLEE_TO };
  };
  // Well above or below it (a mine under home), a blast can't reach the bed, and a bend
  // would walk a tunnel's flee into its wall.
  if (!Array.isArray(home) || Math.abs((pos.y ?? home[1]) - home[1]) > HOME_LEVEL) return spot(0);
  const off = (s) => Math.hypot(s.x - home[0] - 0.5, s.z - home[2] - 0.5);
  // None far enough (it is by its bed): straight away, as a sideways flee gains nothing on
  // a creeper that follows.
  return FLEE_BENDS.map(spot).find((s) => off(s) >= HOME_KEEP) ?? spot(0);
};

// ---- the observation ------------------------------------------------------------------

// What the notable-block scan looks for, one kind a step (§2).
export const NOTABLE = {
  log: LOGS,
  coal_ore: ["coal_ore", "deepslate_coal_ore"],
  iron_ore: ["iron_ore", "deepslate_iron_ore"],
  copper_ore: ["copper_ore", "deepslate_copper_ore"],
  gold_ore: ["gold_ore", "deepslate_gold_ore"],
  diamond_ore: ["diamond_ore", "deepslate_diamond_ore"],
  water: ["water", "flowing_water"],
  lava: ["lava", "flowing_lava"],
  crafting_table: ["crafting_table"],
  furnace: ["furnace", "lit_furnace"],
  chest: ["chest"],
  bed: ["bed"],
};
export const NOTABLE_KINDS = Object.keys(NOTABLE);

/** The box one scan step reads around the bot. */
export const scanBox = (pos) => ({
  from: { x: Math.floor(pos.x) - SCAN_RADIUS, y: Math.floor(pos.y) - SCAN_HEIGHT, z: Math.floor(pos.z) - SCAN_RADIUS },
  to: { x: Math.floor(pos.x) + SCAN_RADIUS, y: Math.floor(pos.y) + SCAN_HEIGHT, z: Math.floor(pos.z) + SCAN_RADIUS },
});

/** The nearest of the locations one scan step found, as [x, y, z], or null. */
export const nearestOf = (pos, hits) => {
  let best = null;
  let bestD = Infinity;
  for (const h of hits) {
    const d = Math.hypot(h.x + 0.5 - pos.x, h.y - pos.y, h.z + 0.5 - pos.z);
    if (d < bestD) {
      best = [h.x, h.y, h.z];
      bestD = d;
    }
  }
  return best;
};

export const HOSTILE = new Set([
  "zombie", "husk", "drowned", "zombie_villager", "skeleton", "stray", "bogged", "creeper", "spider",
  "cave_spider", "enderman", "witch", "slime", "phantom", "pillager", "vindicator", "evoker", "ravager",
  "vex", "blaze", "ghast", "magma_cube", "hoglin", "zoglin", "piglin_brute", "wither_skeleton",
  "silverfish", "endermite", "guardian", "elder_guardian", "warden", "breeze", "shulker",
]);

const round = (v) => Math.round(v * 10) / 10;

/** Text a player wrote (a gamertag, a name tag), marked so the backend fences it before
 * any model reads it (§2). Never prose: always its own field. */
export const untrusted = (text) => ({ untrusted: clean(text).slice(0, UNTRUSTED_MAX) });

const phaseOf = (t) => (t < 12000 ? "day" : t < 13000 ? "dusk" : t < 23000 ? "night" : "dawn");

/** The bot's home, from its placement record: the bed it placed last in `dim`, and how
 * many of its chests are within reach of it. null with no bed of its own there. */
export const homeOf = (entries, dim) => {
  const bed = entries.filter((e) => e[3] === dim && isHomeBed(e[4])).at(-1);
  if (!bed) return null;
  const near = entries.filter(
    (e) => e[3] === dim && isChest(e[4]) && Math.max(Math.abs(e[0] - bed[0]), Math.abs(e[1] - bed[1]), Math.abs(e[2] - bed[2])) <= TABLE_REACH,
  );
  const home = { bed: [bed[0], bed[1], bed[2]], chests: near.length };
  // The newest, the one a walk home goes to before putting away: from the bed's far
  // side a chest in reach of the bed can be out of the bot's (seen on the box, 2026-12-30).
  if (near.length) home.chest = near.at(-1).slice(0, 3);
  // Its own table and furnace, for the armor it makes at home: the newest of each near the
  // bed. Further out than a chest, as one placed from where a walk home ended can be; the
  // routine walks to it before using it.
  const station = (is) =>
    entries.filter((e) => e[3] === dim && is(e[4]) && Math.max(Math.abs(e[0] - bed[0]), Math.abs(e[1] - bed[1]), Math.abs(e[2] - bed[2])) <= STATION_REACH).at(-1);
  const table = station((id) => bare(id) === "crafting_table");
  const furnace = station(isFurnace);
  if (table) home.table = table.slice(0, 3);
  if (furnace) home.furnace = furnace.slice(0, 3);
  // Its torches inside the wall's ring: a dark ring is where mobs spawn by the bed.
  const torches = entries.filter(
    (e) => e[3] === dim && bare(e[4]) === "torch" && Math.max(Math.abs(e[0] - bed[0]), Math.abs(e[1] - bed[1]), Math.abs(e[2] - bed[2])) < WALL_RADIUS,
  );
  if (torches.length) home.torches = torches.length;
  // Its torches round the home too, out to past the ring the routine lights outside the
  // wall: their columns, which it doesn't light again.
  const round = entries.filter(
    (e) => e[3] === dim && bare(e[4]) === "torch" && Math.max(Math.abs(e[0] - bed[0]), Math.abs(e[2] - bed[2])) <= TORCH_RING + 2 && Math.abs(e[1] - bed[1]) <= 6,
  );
  if (round.length) home.lit = round.map((e) => [e[0], e[2]]);
  return home;
};

// ---- choosing a home ------------------------------------------------------------------

// A bed goes down on open, level ground: under a canopy mobs live by day (trial 20, the
// box, 2026-12-31: a dark oak forest killed it twice in daylight and a creeper took the bed
// in ten minutes), and the wall wants a ring within a block of the bed's height.
// As far as 40 out: trial 21 (same day) found no 9x9 within 16 of its forest spawn and
// stopped. Nearest first, so a near spot costs no more than before.
export const SETTLE_RADIUS = 40;
const SETTLE_CLEAR = WALL_RADIUS + 1;
// Trees within reach of home: its tools and table come from logs, and trial 21 (2026-12-31)
// settled on bare plains, wore out its pickaxes and stopped with no tree within 32. The
// open spot nearest to one with a tree within TREES_NEAR wins, else the nearest open spot.
// Trees are found once on a coarse grid (every TREES_STEP columns: a crown is wider), so
// a spot's check reads no blocks.
export const TREES_NEAR = 20;
const TREES_STEP = 3;
// Logs, leaves and the nether fungi's stems: a pumpkin or melon stem is a farm.
const TREE_TOP = /(_log|_leaves|^crimson_stem|^warped_stem)$/;
const GROUND = /^(grass_block|dirt|coarse_dirt|podzol|rooted_dirt|mycelium|moss_block|mud|sand|red_sand|gravel|stone|andesite|diorite|granite|tuff|deepslate)$/;

/** The nearest spot within SETTLE_RADIUS of `center` for a bed: every column of the square
 * SETTLE_CLEAR round it topped by plain ground under open sky, within a block of the spot's
 * height, and its four sides at that height, where the bed's head may go. `groundAt(x, z)`
 * is a column's topmost block under its ground cover, { y, id }, or null (unloaded);
 * `allowed(spot)` a spot the pack would place on (no protected point, no gateway). One with
 * a tree within TREES_NEAR first. The bed's spot, { x, y, z }, or null. */
export const homeSpot = (center, groundAt, allowed = () => true) => {
  const cx = Math.floor(center.x);
  const cz = Math.floor(center.z);
  const cols = new Map();
  const top = (x, z) => {
    const k = `${x},${z}`;
    if (!cols.has(k)) cols.set(k, groundAt(x, z) ?? null);
    return cols.get(k);
  };
  const col = (x, z) => {
    const g = top(x, z);
    return g && GROUND.test(bare(g.id)) ? g.y : null;
  };
  const trees = [];
  const far = SETTLE_RADIUS + TREES_NEAR;
  for (let i = -far; i <= far; i += TREES_STEP) {
    for (let j = -far; j <= far; j += TREES_STEP) {
      const g = top(cx + i, cz + j);
      if (g && TREE_TOP.test(bare(g.id))) trees.push([cx + i, cz + j]);
    }
  }
  const treed = (x, z) => trees.some(([tx, tz]) => Math.max(Math.abs(tx - x), Math.abs(tz - z)) <= TREES_NEAR);
  const spots = [];
  for (let dx = -SETTLE_RADIUS; dx <= SETTLE_RADIUS; dx++) {
    for (let dz = -SETTLE_RADIUS; dz <= SETTLE_RADIUS; dz++) spots.push([cx + dx, cz + dz, dx * dx + dz * dz]);
  }
  spots.sort((a, b) => a[2] - b[2]);
  const sides = [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]];
  // First only spots with a tree in reach, a check that reads nothing, before their square;
  // then, none found, any open spot.
  const scan = (needTree) => {
    for (const [x, z] of spots) {
      if (needTree && !treed(x, z)) continue;
      const y0 = col(x, z);
      if (y0 === null) continue;
      // The spot's own rules before its square: near protected ground every level spot
      // would otherwise scan 81 columns, which at 40 out is seconds of one tick.
      if (!sides.every(([i, j]) => allowed({ x: x + i, y: y0 + 1, z: z + j }))) continue;
      let ok = true;
      for (let i = -SETTLE_CLEAR; ok && i <= SETTLE_CLEAR; i++) {
        for (let j = -SETTLE_CLEAR; ok && j <= SETTLE_CLEAR; j++) {
          const y = col(x + i, z + j);
          ok = y !== null && Math.abs(y - y0) <= 1;
        }
      }
      ok = ok && [[1, 0], [-1, 0], [0, 1], [0, -1]].every(([i, j]) => col(x + i, z + j) === y0);
      if (ok) return { x, y: y0 + 1, z };
    }
    return null;
  };
  return (trees.length ? scan(true) : null) ?? scan(false);
};

/** The observation (§2): structured fields, never player text outside `untrusted`, and at
 * most OBS_MAX characters once stringified, cutting the least useful parts first. */
export const observation = (o) => {
  const inv = {};
  for (const it of o.items ?? []) inv[bare(it.typeId)] = (inv[bare(it.typeId)] ?? 0) + it.amount;
  const mobs = [...(o.mobs ?? [])]
    .map((m) => {
      const type = bare(m.typeId);
      const out = { type, d: round(m.d), hostile: HOSTILE.has(type) };
      if (m.nameTag) out.tag = untrusted(m.nameTag);
      return out;
    })
    .sort((a, b) => Number(b.hostile) - Number(a.hostile) || a.d - b.d);
  const players = [...(o.players ?? [])].map((p) => ({ name: untrusted(p.name), d: round(p.d) })).sort((a, b) => a.d - b.d);
  const blocks = {};
  for (const k of NOTABLE_KINDS) if (o.blocks?.[k]) blocks[k] = o.blocks[k];
  const obs = {
    pos: { x: round(o.pos.x), y: round(o.pos.y), z: round(o.pos.z) },
    dim: bare(o.dim),
    facing: facing(o.view ?? { x: 0, y: 0, z: 1 }).name,
    health: round(o.health),
    hunger: o.hunger === undefined ? null : round(o.hunger),
    time: { tick: o.time ?? 0, phase: phaseOf(o.time ?? 0) },
    held: o.held ? bare(o.held) : null,
    inv,
    blocks,
    mobs,
    players,
  };
  if (o.home) obs.home = o.home;
  const worn = {};
  for (const [slot, id] of Object.entries(o.worn ?? {})) if (id) worn[slot] = bare(id);
  if (Object.keys(worn).length) obs.worn = worn;
  const size = () => JSON.stringify(obs).length;
  // Far mobs and players, then the rarest stacks, then the farthest blocks, go first.
  const trims = [
    () => obs.mobs.length > 4 && obs.mobs.pop(),
    () => obs.players.length > 4 && obs.players.pop(),
    // Tools last: a single pickaxe is the rarest stack, and a loop that reads the bag
    // must not think it has none.
    () => {
      // A bed or chest in the pack is a home to make (routine settleStep), and wool one to
      // come: a cut one would have the bot kill sheep for wool it holds.
      const rare = Object.entries(obs.inv).filter(([id]) => !isTool(id) && !MAKING(id) && !isBed(id) && !isWool(id) && id !== "chest").sort((a, b) => a[1] - b[1]);
      return Object.keys(obs.inv).length > 8 && rare.length > 0 && delete obs.inv[rare[0][0]];
    },
    () => obs.mobs.length > 0 && obs.mobs.pop(),
    () => obs.players.length > 0 && obs.players.pop(),
    () => Object.keys(obs.blocks).length > 0 && delete obs.blocks[Object.keys(obs.blocks).at(-1)],
    () => Object.keys(obs.inv).length > 0 && delete obs.inv[Object.keys(obs.inv).at(-1)],
  ];
  for (const trim of trims) {
    while (size() > OBS_MAX - 12) {
      obs.cut = true;
      if (!trim()) break;
    }
  }
  return obs;
};

// ---- the kept inventory ---------------------------------------------------------------

/** The inventory as a dynamic property holds it: [[slot, id, amount]]. Only the id and
 * the amount are kept: an enchantment or a name is lost across a despawn. */
export const packInventory = (slots) => JSON.stringify(slots.map(({ slot, typeId, amount }) => [slot, typeId, amount]));

export const unpackInventory = (raw) => {
  try {
    const rows = JSON.parse(raw);
    if (!Array.isArray(rows)) return [];
    return rows
      .filter((r) => Array.isArray(r) && Number.isInteger(r[0]) && typeof r[1] === "string" && ITEM.test(r[1]) && Number.isInteger(r[2]) && r[2] > 0 && r[2] <= 64)
      .map(([slot, typeId, amount]) => ({ slot, typeId, amount }));
  } catch {
    return [];
  }
};
