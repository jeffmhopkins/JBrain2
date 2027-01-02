// The bot's standing routine (docs/plans/MINECRAFT_BOT_PLAN.md §B2b, step 3): mine from
// home by day, walk home and put things away before dark, sleep, and again. Code decides
// every step, never the model. It lives in the pack, not the backend, so a pack push
// changes it with no update (the owner, 2026-12-31): the backend only asks the `plan` op
// for the next step and runs it through the same wrapper and protected-points send as a
// goal's. `decide` and `learn` are pure over the observation and this small state, which
// the pack keeps on the world, so a reload mid-run carries on.

// The game's clock: a day is 24,000 ticks; the routine heads home from DUSK and sleeps
// from NIGHT (a bed works from 12,542) until the morning.
export const DAY_TICKS = 24000;
export const DUSK = 11000;
export const NIGHT = 12542;
export const MORNING = 23460;
// Home is where the bed is: within this, the bot is home.
export const HOME_NEAR = 3;
// How far under home's level a site walk may end and still be ground to mine from.
export const SITE_BELOW = 8;
// How far a homeless bot walks after dark to its table for the bed.
export const CAMP_NEAR = 8;
// Walks home tried from such a cave before the run stops.
export const CAVE_TRIES = 3;
// How far over or under the bed still counts as home: its floor, a step, a slab.
export const HOME_RISE = 3;
// Farther than this from its bed at nightfall, with a straw bed in the pack (26.3: one
// night, breaks on waking, no respawn point), it sleeps where it is rather than walk home
// through the dark: trial 16 (2026-12-31) died twice walking 300 blocks home.
export const CAMP_FAR = 32;
// The home's wall stands this far out from the bed (bot_rules WALL_RADIUS).
const WALL_RADIUS = 3;
// The ring of torches outside the wall (bot_rules TORCH_RING).
export const TORCH_RING = 8;
// Within this of its chest on every axis, the pack can open it (its reach is 4, and a walk
// ends within 2 of the spot asked for, so the chest is the walk's target).
export const CHEST_NEAR = 3;
// Each mine its own site, in parallel lanes running north and south away from home: a
// stair spiraled down beside another's digs out its floors, and a tunnel across another's
// runs into its stair. Lanes are a branch's reach either side apart, with room between,
// and start this far out so the home's bed and chests are never dug near.
export const LANE_STEP = 11;
export const SITE_OUT = 6;
export const MINE_LENGTH = 32;
export const BRANCH_EVERY = 4;
export const BRANCH_LEN = 4;
// A mine's moves (a stair step, a tunnel or branch block) take about this long, stair and
// walk back up included: trial 7 (2026-12-30) took 7 minutes for ~146. A mine that can't
// be back by dusk is shortened, and one under MINE_LENGTH_MIN long isn't started: that
// trial's second mine began at noon and was still out at night, where a creeper got it.
export const MINE_MOVE_TICKS = 60;
export const MINE_LENGTH_MIN = 8;
// Mines aim for this height (iron is common around it), never more than strip_mine's 48
// stairs down from where they start.
export const MINE_Y = 16;
export const STAIRS_MAX = 48;
// Buried ores a mine reported, dug to afterward: the ones worth a trip, a few a mine.
export const WANTED_ORES = new Set([
  "iron_ore", "deepslate_iron_ore", "coal_ore", "deepslate_coal_ore",
  "gold_ore", "deepslate_gold_ore", "diamond_ore", "deepslate_diamond_ore",
]);
export const ORE_TRIPS = 3;
// A walk back to a mine's start for its ore trips, after a flee.
export const BACK_TO_MINE = "back to the mine";
// Interruptions in a row (nothing done between) that stop the routine.
export const INTERRUPTS_MAX = 10;
// Deaths in one run that stop it: a place where mobs keep killing it (the third box
// trial, 2026-12-30, died three times in two minutes) is no place to work.
export const DEATHS_MAX = 4;
// The most walks in a row: a day's longest run is a few (to the site, home, the chest).
export const WALKS_MAX = 12;
// A bed this far from the one the run began with is another home, not the same one put
// back: an older bed of the bot's, found once a blast took the newest (the box,
// 2026-12-30: it walked 200 blocks to one at night and died on the way, four times).
export const HOME_MOVED = 16;
// A deposit's failures that every night would repeat (bot.js depositTask).
const CHEST_LASTING = ["needs a chest it placed", "its chest is joined", "the chest's container"];
// The pack's reach for `mine_to` (bot_rules.js MINE_TO_*): an ore past it is refused, so
// it is never a trip.
export const MINE_TO_SIDE = 24;
export const MINE_TO_DOWN = 48;
export const MINE_TO_UP = 8;
// Hurt under REST_BELOW by day, it rests at home until REST_UNTIL: a fight ends at the
// pack's LOW_HEALTH (6), and a walk to work on that is one zombie from a death. It heals
// only fed to REGEN_HUNGER (the game's), and gives up after REST_MAX_TICKS (a mob at the
// bed keeps it from healing), once a day.
export const REST_BELOW = 12;
export const REST_UNTIL = 18;
export const REGEN_HUNGER = 18;
export const REST_MAX_TICKS = 2400;
// Shot at and hurt, it holes up where it got away to, out of the arrows, rather than
// walk home into them: trial 60 (2027-01-02, a birch wood) ran 8 blocks from a skeleton
// by its bed four times, walked back to rest each time, and died four times. Tries of
// that hole before it is healed again.
export const SHOT_HOLES = 3;
// A failed walk this much nearer its goal is sent again, CRAWLS_MAX times running.
export const WALK_GAIN = 4;
// With a bed and no open ground for a home in the pack's reach: legs walked on to look again.
export const SETTLE_LEG = 48;
export const SETTLE_LEGS = 6;
// A table the game didn't place: tried again this many blocks off the bed, this many times
// a day.
export const TABLE_ASIDE = 2;
export const TABLE_ASIDES = 2;
// Mine sites skipped in a row for a walk there that failed, before such walks are faults.
export const SITE_WALK_SKIPS = 4;
export const CRAWLS_MAX = 6;
// The pack's holeDaylight (bot_rules HOLE_OUT_TICKS to 11000): a hole begun then rests.
export const SHOT_FROM = 2000;
export const SHOT_UNTIL = 11000;
// Torches kept inside the home's wall, at its inner corners: a dark ring is where mobs
// spawn by the bed (trial 17, 2026-12-31: four deaths inside its own wall in one night,
// then a creeper took the bed). Two at its corners light all of it.
export const HOME_TORCHES = 2;
// The pack places within 3 of the bot (bot_rules PLACE_REACH), measured to the spot's
// center with its height: a little under, on the flat.
const PLACE_NEAR = 2.8;
const COALS = ["coal", "charcoal"];
// A verb that failed this many times in a row stops the routine, rather than loop on it.
export const FAILS_MAX = 3;
export const PICKAXES = ["diamond_pickaxe", "iron_pickaxe", "stone_pickaxe", "wooden_pickaxe"];
// The iron armor it makes at home, most protection first, with the ingots each takes. A
// slot already in iron or better is done.
export const IRON_ARMOR = [["iron_chestplate", 8], ["iron_leggings", 7], ["iron_helmet", 5], ["iron_boots", 4]];
const ARMOR_SLOT = { helmet: "Head", chestplate: "Chest", leggings: "Legs", boots: "Feet" };
const STRONG = /^(iron|diamond|netherite)_/;
// Worn armor the routine replaces; anything else worn in a slot (iron up, or an elytra
// or a pumpkin the pack leaves on) covers it.
const WEAK = /^(leather|golden|chainmail)_/;
// One coal (or charcoal) smelts this many.
export const COAL_SMELTS = 8;
export const FURNACE_COBBLE = 8;
// The blocks a wall is built of, as the pack's FILL.
const PLAIN = ["cobblestone", "cobbled_deepslate", "dirt", "stone", "deepslate", "tuff", "granite", "diorite", "andesite"];
// Stacks of cobblestone asked of the chest a morning: a wall on a slope takes over 64.
export const WALL_ASKS = 2;
const plain = (inv) => PLAIN.reduce((n, id) => n + (inv[id] ?? 0), 0);

/** What the routine remembers between steps. */
export const freshState = () => ({
  mines: 0,
  stored_tonight: false,
  // Set when a mine came back full: home to put things away before the next one.
  full: false,
  ores: [],
  fails: 0,
  last_verb: "",
  // Set when a step can't be done yet (no sleeping with a mob near, players still up):
  // the runner waits a while before deciding again.
  pause: false,
  // The mine whose site the bot last walked to: a walk ends near the spot, never on it,
  // so arriving counts as being there.
  at_site: -1,
  // Set by a putting away, cleared once a dig breaks something: a pack still full with
  // nothing broken since can't be emptied (all of it kit).
  emptied: false,
  // Pickaxes asked of the chest since the bot last had one: each is tried once.
  withdrawn: [],
  // Where the mine whose ores are pending started: their trips go from there.
  ores_from: null,
  // Reflexes that cut a verb short since the last one done: one that fires every verb
  // (eating that fails, a creeper that follows) would otherwise loop for hours.
  interrupts: 0,
  // Walks in a row with nothing else between: a policy that sends it back and forth never
  // fails a step, so this is what stops it.
  walks: 0,
  // Set when a dig cut short underground kept its stair out: the bot retraces it with
  // leave_mine before any walk, which can't climb a stair (the box, 2026-12-30).
  leave: false,
  // Set when a night's sleep failed (a mob near, players up): the rest of the night is
  // spent in a covered hole, as a home in the open is where trial 6 died four times.
  hole_next: false,
  shot_dark: false,
  // The bot is down its hole: it stays until the pack climbs out at sunup.
  in_hole: false,
  // A shooter hurt it and it got away (obs.shot_at): a rest hole next (SHOT_HOLES). `shot_hole`: the
  // hole it is in is that rest, not a night's.
  shot: false,
  shot_hole: false,
  shot_holes: 0,
  shot_seen: null,
  // A respawn saw its own things lying where it died: it goes back for them once, by day
  // (trial 8 lost two pickaxes and its whole kit and stopped for want of one).
  recover: false,
  // The bed the run began with: a bed put back near it is taken as the home.
  home: null,
  // Set once a morning's armor work is done or can't go on: the rest of the day is mining,
  // and the next morning tries again.
  armor_done: false,
  // What it asked the chest for toward armor this morning: each kind once.
  armor_asked: [],
  // Kinds of log it looked for by home today and found none of: each is looked for once.
  wood_tried: [],
  wood_roams: 0,
  wood_heading: 0,
  // Set once it put down a crafting table toward a pickaxe today.
  wood_placed: false,
  // The last walk home ended at its shut gate, outside: it opens it from there.
  at_gate: false,
  // Where a homeless bot puts its bed down (the pack's homeSpot), and how many times it
  // couldn't.
  settle: null,
  settle_fails: 0,
  // Set once today's chest for a home without one was tried.
  chest_tried: false,
  camp_placed: false,
  // Shears tried on sheep toward a bed this run, found or not.
  shear_tries: 0,
  shear_got: 0,
  // Days whose look for sheep ran out of tries, and whether a night has passed since.
  sheep_days: 0,
  sheep_night: false,
  shear_why: "",
  shear_wait: false,
  // The last look saw only wooly sheep it had given up on: walked on from, not waited by.
  shear_far: false,
  shear_from: null,
  shear_roams: 0,
  sheep_legs: 0,
  sheep_heading: 0,
  // A homeless bot's own table, once set down ([x, y, z]); whether setting it down
  // failed this run; tonight's holes that failed, and the spots moved to for them.
  bm_table: null,
  bm_failed: false,
  homeless_holes: 0,
  // With a bed and no open ground near: legs walked on to look again, this run.
  settle_legs: 0,
  homeless_moved: 0,
  camp_tried: false,
  // The time of day a rest at home began (null: not resting), and whether today's rest
  // ran out without healing.
  rest_from: null,
  rest_done: false,
  // Today's torches: the corner spots a placing failed at, the corners lit (or placed
  // and not counted), the corner last walked to, what was asked of the chest, and whether
  // there is no more to do until tomorrow.
  torch_tried: [],
  torch_lit: [],
  torch_walked: "",
  torch_asked: [],
  torch_done: false,
  torch_on: false,
  // Set once today's wooden-to-stone pickaxe craft was tried, made or not.
  upgrade_tried: false,
  // Armor work under way: it goes on away from the bed, by its table or furnace.
  armor_on: false,
  // The stations it placed this morning: one still not its home's isn't placed again.
  armor_placed: [],
  // The home's wall (bot_rules wallPlan). Whether it stands and its gate is shut is the
  // pack's word (the observation's home.wall), as this state starts again each run. Kept
  // here: a bed whose ground refused one, the plain blocks a build asked for, whether
  // today's build (a repair, once it stands) was tried and the chest asked for blocks,
  // and whether tonight's close was tried.
  wall_refused: "",
  wall_need: 0,
  wall_tried: false,
  wall_asked: 0,
  gate_tried: false,
  // Set to why when the routine can't go on (the chests are full): it stops.
  halt: "",
  // Why the last failed verb failed, for the stop after FAILS_MAX of them.
  fail_why: "",
  // Where the body last stood, for a spawn back there once a reload took it.
  last_at: null,
  // The pack load that last planned: a body gone in another is one a push took.
  load: "",
  // The progress the status route shows.
  blocks: 0,
  ores_dug: 0,
  deaths: 0,
});

/** One verb to send, or `wait` (nothing to do yet), or `stop` with why. `site`: for a
 * walk to a dig site, which mine's. `start`: for a strip mine, where it starts, which its
 * ores' trips are measured from. */
export const step = (verb, args = {}, extra = {}) => ({ verb, args, why: "", site: null, start: null, ...extra });

export const WOODS = ["oak", "spruce", "birch", "jungle", "acacia", "dark_oak", "mangrove", "cherry", "pale_oak"];

// The recipe's cobble: any of the three stones a stone tool takes.
const cobbleOf = (inv) => (inv.cobblestone ?? 0) + (inv.cobbled_deepslate ?? 0) + (inv.blackstone ?? 0);

/** A new pickaxe's next step: stone with cobblestone in hand, else wood (trial 14 died down a
 * mine with all of it, and stopped with nothing to make one from). Sticks from planks,
 * planks from a log, a log from a tree by home (each kind looked for once a day), and a
 * crafting table made and set down by the bed if the home has none. Null when there is no
 * way to one. */
export const pickaxeStep = (obs, inv, st) => {
  const tag = { wood: true };
  const home = obs.home ?? {};
  const pos = obs.pos ?? {};
  const planks = WOODS.reduce((n, w) => n + (inv[`${w}_planks`] ?? 0), 0);
  const sticks = inv.stick ?? 0;
  // Iron first, with ingots the armor work left in the pack: a pickaxe iron ore wants.
  const pick = (inv.iron_ingot ?? 0) >= 3 ? "iron_pickaxe" : cobbleOf(inv) >= 3 ? "stone_pickaxe" : "wooden_pickaxe";
  const head = pick === "wooden_pickaxe" ? 3 : 0;
  if (sticks >= 2 && home.table && planks >= head) return toBlock(home.table, pos, tag) ?? step("craft", { item: pick, count: 1 }, tag);
  if (sticks >= 2 && inv.crafting_table && !home.table) {
    // Set down once a day: one the home still doesn't count was put down out of its reach.
    if (st.wood_placed) return null;
    // Round the bed, still within home: from out of it the walk home would undo the step.
    const bed = home.bed;
    if (st.table_aside && Array.isArray(bed)) {
      st.table_aside = false;
      const [dx, dz] = HEADINGS[(st.table_fails ?? 0) % 4];
      return step("go_to", { x: bed[0] + 0.5 + dx * TABLE_ASIDE, y: bed[1], z: bed[2] + 0.5 + dz * TABLE_ASIDE }, tag);
    }
    return step("place", { block: "crafting_table", at: "ahead" }, tag);
  }
  if (sticks < 2 && planks >= 2) return step("craft", { item: "stick", count: 4 }, tag);
  if (sticks >= 2 && !home.table && planks >= 4) return step("craft", { item: "crafting_table", count: 1 }, tag);
  const log = WOODS.find((w) => (inv[`${w}_log`] ?? 0) > 0);
  if (log) return step("craft", { item: `${log}_planks`, count: 4 }, tag);
  // No tree by home: out along a line to look, a few legs a day. Trial 54 (2027-01-01, a
  // new world) wore out its first pickaxe with every kind looked for by home, and stopped.
  const look = WOODS.find((w) => !st.wood_tried.includes(w));
  if (look) return step("collect", { block: `${look}_log`, count: 2 }, tag);
  // Out only while the walk there and back fits before dusk, at a block a second.
  const tick = int(obs.time?.tick ?? 0) || 0;
  if (2 * ((st.wood_roams ?? 0) + 1) * WOOD_ROAM * WALK_BLOCK_TICKS > beforeDusk(tick)) return null;
  return woodLook(obs, st, tag, false, PICK_WOOD_ROAMS);
};

export const phase = (tick) => {
  const t = mod(tick, DAY_TICKS);
  if (NIGHT <= t && t < MORNING) return "night";
  if (DUSK <= t && t < NIGHT) return "dusk";
  return "day";
};

const mod = (a, n) => ((a % n) + n) % n;
// Python's int(): toward zero, as the routine was first written and tested.
const int = (v) => Math.trunc(Number(v));

const dist = (a, b) => Math.hypot(a.x - b[0] - 0.5, a.z - b[2] - 0.5);

export const mineDir = (n) => ["north", "south"][n % 2];

/** How far mine `n` stairs down: `down` or up to 3 less, so the stair's open square lies
 * on the far side of the bot's start from home. The pack turns the spiral by `down % 4`
 * (bot_rules.js stripPlan); one between the start and home is a pit on the straight walk
 * home, which the bot falls into and can't climb out of (seen on the box, 2026-12-30). A
 * north mine's square is east of the start at 1 and west at 2; a south mine's the other
 * way about. `lane` is the start's x less home's: 0 (the bed's own column) is safe either
 * way, as the walk home never leaves it. */
export const stairs = (down, n, lane) => {
  const east = lane > 0;
  const want = n % 2 ? (east ? 2 : 1) : lane >= 0 ? 1 : 2;
  if (down < want) return 0;
  return down - mod(down - want, 4);
};

/** A walk to the home's chest when the bot is out of its reach, or null. The pack opens a
 * chest within TABLE_REACH (4, on every axis) of the bot. */
const toChest = (obs, pos) => {
  const chest = obs.home?.chest;
  if (!Array.isArray(chest) || chest.length !== 3 || !pos || pos.x === undefined) return null;
  const far = Math.max(Math.abs(pos.x - chest[0] - 0.5), Math.abs(pos.z - chest[2] - 0.5));
  if (far <= CHEST_NEAR && Math.abs(pos.y - chest[1]) <= CHEST_NEAR) return null;
  return step("go_to", { x: chest[0] + 0.5, y: chest[1], z: chest[2] + 0.5 });
};

/** A walk to within reach of one of the home's blocks (`at`, [x, y, z]), or null. */
const toBlock = (at, pos, tag = { armor: true }) => {
  if (!Array.isArray(at) || at.length !== 3 || !pos || pos.x === undefined) return null;
  const far = Math.max(Math.abs(pos.x - at[0] - 0.5), Math.abs(pos.z - at[2] - 0.5));
  if (far <= CHEST_NEAR && Math.abs(pos.y - at[1]) <= CHEST_NEAR) return null;
  return step("go_to", { x: at[0] + 0.5, y: at[1], z: at[2] + 0.5 }, tag);
};

/** The next step toward the home's torches, at home, or null: placed at an inner corner
 * of the wall's ring, crafted from coal and a stick (no table: a 2x2 recipe), the coal
 * asked of the chest once a day. */
export const torchStep = (obs, st) => {
  const home = obs.home ?? {};
  const bed = home.bed;
  if (st.torch_done || !Array.isArray(bed)) return null;
  // The inner corners first (two of them); then a ring outside the wall, TORCH_RING out.
  // An inner corner every height of which refused one today is passed by for the ring.
  const ri = WALL_RADIUS - 1;
  const lit = new Set((Array.isArray(home.lit) ? home.lit : []).map((c) => String(c)));
  const innerOpen = [[ri, ri], [-ri, -ri], [ri, -ri], [-ri, ri]].some(
    ([dx, dz]) =>
      !lit.has(`${bed[0] + dx},${bed[2] + dz}`) &&
      [0, 1, -1].some((dy) => !st.torch_tried.includes(`${bed[0] + dx},${bed[1] + dy},${bed[2] + dz}`)),
  );
  const inner = (home.torches ?? 0) < HOME_TORCHES && innerOpen;
  const r = inner ? WALL_RADIUS - 1 : TORCH_RING;
  const spots = inner
    ? [[r, r], [-r, -r], [r, -r], [-r, r]]
    : [[r, 0], [0, r], [-r, 0], [0, -r], [r, r], [-r, -r], [r, -r], [-r, r]];
  const heights = inner ? [0, 1, -1] : [0, 1, -1, 2, -2];
  const dark = spots.filter(([dx, dz]) => !lit.has(`${bed[0] + dx},${bed[2] + dz}`));
  if (!dark.length) return null;
  const inv = obs.inv ?? {};
  const pos = obs.pos ?? {};
  const tag = { torch: true };
  if (inv.torch) {
    if (pos.x === undefined) return null;
    const feet = `${Math.floor(pos.x)},${Math.floor(pos.z)}`;
    // Each spot's column, at the bed's height and then a step up or down (a home on a
    // slope): its first height not yet tried today. Never the column the bot stands in,
    // which the pack refuses.
    const columns = dark
      .map(([dx, dz]) => [bed[0] + dx, bed[2] + dz])
      .filter(([x, z]) => !st.torch_lit.includes(`${x},${z}`) && `${x},${z}` !== feet)
      .map(([x, z]) => [x, heights.map((dy) => bed[1] + dy).find((y) => !st.torch_tried.includes(`${x},${y},${z}`)), z])
      .filter(([, y]) => y !== undefined);
    if (!columns.length) {
      st.torch_done = true;
      return null;
    }
    columns.sort((p, q) => dist(pos, p) - dist(pos, q));
    // The corner it last walked to, while it has a height left: a fresh sort after a walk
    // could pick another, and the walks go back and forth.
    const c = columns.find(([x, , z]) => `${x},${z}` === st.torch_walked) ?? columns[0];
    const col = `${c[0]},${c[2]}`;
    // Out of reach: a walk to it, once a corner. The walk ends within 2 of it, in reach.
    if (dist(pos, c) > PLACE_NEAR && st.torch_walked !== col) {
      st.torch_walked = col;
      return step("go_to", { x: c[0] + 0.5, y: c[1], z: c[2] + 0.5 }, tag);
    }
    return step("place", { block: "torch", at: { x: c[0], y: c[1], z: c[2] } }, { ...tag, corner: c.join(",") });
  }
  const coal = COALS.find((k) => (inv[k] ?? 0) > 0);
  const planks = WOODS.reduce((n, w) => n + (inv[`${w}_planks`] ?? 0), 0);
  const sticks = (inv.stick ?? 0) >= 1;
  if (coal && sticks) return step("craft", { item: "torch", count: 4 }, tag);
  if (coal && planks >= 2) return step("craft", { item: "stick", count: 4 }, tag);
  const log = WOODS.find((w) => (inv[`${w}_log`] ?? 0) > 0);
  if (coal && log) return step("craft", { item: `${log}_planks`, count: 4 }, tag);
  // A night's putting away leaves neither in the pack (only tools, food and torches are
  // kit): each asked of the chest once a day.
  const want = !coal ? "coal" : "stick";
  if (home.chests && !st.torch_asked.includes(want)) {
    const walk = toChest(obs, pos);
    return walk ? { ...walk, ...tag } : step("withdraw", { item: want, count: want === "coal" ? 2 : 4 }, tag);
  }
  // Short of it for now, not for the day: a mine brings coal, a pickaxe's wood leaves
  // sticks (trial 18, 2026-12-31: none in the chest at sunup, two in hand by noon).
  return null;
};

/** The morning's next step toward iron armor, at home, or null when there is none to take
 * (the slots are in iron, or it lacks what the next piece takes). Trial 10 (2026-12-31):
 * three zombies at once in the rain killed it in a few minutes, pickaxe in hand. Raw iron
 * comes from its mines, put away each night, so it is asked of the chest. Every step is
 * marked `armor`: one that fails ends the morning's armor work, never the routine. */
export const armorStep = (obs, st) => {
  if (st.armor_done) return null;
  const worn = obs.worn ?? {};
  const inv = obs.inv ?? {};
  // A piece carried counts as worn: the pack puts it on within a second, maybe after this
  // observation was read.
  const covered = (kind) =>
    (worn[ARMOR_SLOT[kind]] && !WEAK.test(String(worn[ARMOR_SLOT[kind]]))) || Object.keys(inv).some((id) => STRONG.test(id) && id.endsWith(`_${kind}`));
  const missing = IRON_ARMOR.filter(([id]) => !covered(id.split("_")[1]));
  if (!missing.length) return null;
  const [piece, cost] = missing[0];
  // What the whole set still takes: asked of the chest at once, as each kind is asked
  // only once a morning.
  const total = missing.reduce((n, [, c]) => n + c, 0);
  const pos = obs.pos ?? {};
  const home = obs.home ?? {};
  const armor = { armor: true };
  const ask = (item, count) => {
    if (count < 1 || !home.chests || st.armor_asked.includes(item)) return null;
    return toBlock(home.chest, pos) ?? step("withdraw", { item, count }, armor);
  };
  // A station goes down from beside the bed only, where homeOf counts it: one placed from
  // further off went uncounted, and another was made and placed, over and over. One
  // placed this morning that still isn't counted ends the armor work for the day.
  const bed = home.bed;
  const place = (block) => {
    if (st.armor_placed.includes(block)) {
      st.armor_done = true;
      return null;
    }
    if (dist(pos, bed) <= HOME_NEAR) return step("place", { block, at: "ahead" }, armor);
    return step("go_to", { x: bed[0] + 0.5, y: bed[1], z: bed[2] + 0.5 }, armor);
  };
  // A table carried is kept through the night's putting away (kitSlots), so one never
  // given is no armor work at all.
  if (!home.table) return inv.crafting_table ? place("crafting_table") : null;
  const ingots = inv.iron_ingot ?? 0;
  if (ingots >= cost) return toBlock(home.table, pos) ?? step("craft", { item: piece, count: 1 }, armor);
  const kept = ask("iron_ingot", total - ingots);
  if (kept) return kept;
  if (!home.furnace) {
    if (inv.furnace) return place("furnace");
    const cobble = (inv.cobblestone ?? 0) + (inv.cobbled_deepslate ?? 0);
    if (cobble >= FURNACE_COBBLE) return toBlock(home.table, pos) ?? step("craft", { item: "furnace", count: 1 }, armor);
    return ask("cobblestone", FURNACE_COBBLE - cobble);
  }
  const raw = inv.raw_iron ?? 0;
  const smelts = total - ingots;
  const more = ask("raw_iron", smelts - raw);
  if (more) return more;
  const need = cost - ingots;
  if (raw < need) return null;
  // One kind in the furnace's fuel slot: the larger of the two is what covers it, never
  // the sum, or the pack would burn its sticks.
  const coal = Math.max(inv.coal ?? 0, inv.charcoal ?? 0);
  // Each piece is its own smelt, of 8 or fewer: a coal apiece.
  if (coal * COAL_SMELTS < need) return ask("coal", missing.length - coal);
  return toBlock(home.furnace, pos) ?? step("smelt", { item: "raw_iron", count: need }, armor);
};

/** Where mine `n` starts: a lane north then south of home, the lanes alternating east and
 * west of it, further out each pair. */
export const site = (home, n) => {
  const k = Math.floor(n / 2);
  const lane = LANE_STEP * Math.floor((k + 1) / 2) * (k % 2 ? 1 : -1);
  return { x: home[0] + lane, z: home[2] + (n % 2 === 0 ? -SITE_OUT : SITE_OUT) };
};

/** Ticks to the coming dusk. The day phase starts before midnight's wrap (dawn), so a
 * time past dusk is the morning before it. */
const beforeDusk = (tick) => {
  let t = mod(tick, DAY_TICKS);
  if (t >= DUSK) t -= DAY_TICKS;
  return DUSK - t;
};

/** The tunnel's length for a mine started at `tick` with a stair `down` deep: the
 * longest, to MINE_LENGTH, whose moves (each tunnel block with its share of branches, out
 * and back) fit before dusk. */
export const mineLength = (tick, down) => {
  const perBlock = 1 + (2 * BRANCH_LEN) / BRANCH_EVERY;
  const left = beforeDusk(tick) / MINE_MOVE_TICKS - down;
  return Math.max(0, Math.min(MINE_LENGTH, int(left / perBlock)));
};

/** Whether a mine_to from `start` to `at` (its stair down and tunnel across, then the
 * same way back) is done by dusk. */
export const tripFits = (tick, start, at) => {
  if (!start || !at || typeof at !== "object") return true;
  const down = Math.max(0, int(start.y) - int(at.y ?? start.y));
  const across = Math.abs(int(at.x ?? start.x) - int(start.x)) + Math.abs(int(at.z ?? start.z) - int(start.z));
  return 2 * (down + across) * MINE_MOVE_TICKS <= beforeDusk(tick);
};

/** Whether the pack would plan a `mine_to` to `at` from `start` (its refusals). */
export const reachable = (start, at) => {
  if (!start || !at || typeof at !== "object") return false;
  const [dx, dy, dz] = ["x", "y", "z"].map((k) => int(at[k]) - start[k]);
  if (![dx, dy, dz].every(Number.isFinite)) return false;
  if (Math.abs(dx) > MINE_TO_SIDE || Math.abs(dz) > MINE_TO_SIDE || -dy > MINE_TO_DOWN) return false;
  if (dy > MINE_TO_UP || dy > Math.abs(dx) + Math.abs(dz)) return false;
  return !(dx === 0 && dz === 0 && dy >= -2 && dy <= 1);
};

// The pack's FOOD (bot_rules.js), which the eat verb eats from.
export const FOOD_IDS = new Set([
  "golden_carrot", "cooked_beef", "cooked_porkchop", "rabbit_stew", "mushroom_stew", "beetroot_soup",
  "cooked_mutton", "cooked_salmon", "cooked_chicken", "bread", "baked_potato", "cooked_cod", "cooked_rabbit",
  "pumpkin_pie", "apple", "carrot", "beef", "porkchop", "mutton", "melon_slice", "sweet_berries", "cookie",
  "potato", "beetroot", "dried_kelp", "cod", "salmon",
]);

/** Hurt by day: home, a meal if it isn't fed enough to heal, then a wait there until it
 * has, or null to go on. */
const restStep = (obs, st, tick, atHome, goHome) => {
  // Unread (null) is unknown, never 0.
  const health = obs.health == null ? Number.NaN : Number(obs.health);
  const hunger = Number(obs.hunger ?? REGEN_HUNGER);
  const healing = st.rest_from !== null && health < REST_UNTIL;
  if (st.rest_done || !Number.isFinite(health) || !(health < REST_BELOW || healing)) {
    st.rest_from = null;
    return null;
  }
  const food = Object.keys(obs.inv ?? {}).some((id) => FOOD_IDS.has(id));
  // Starving and with nothing to eat, a wait heals nothing.
  if (hunger < REGEN_HUNGER && !food) {
    st.rest_from = null;
    return null;
  }
  if (!atHome) return { ...goHome, why: "hurt: home to rest", rest: true };
  if (st.rest_from === null) st.rest_from = tick;
  // Across the dawn wrap too: a hole_up night ends at MORNING, just short of tick 0.
  if (mod(tick - st.rest_from, DAY_TICKS) > REST_MAX_TICKS) {
    st.rest_done = true;
    st.rest_from = null;
    return null;
  }
  if (hunger < REGEN_HUNGER) return step("eat", {}, { why: "hurt: eating to heal", rest: true });
  return step("wait", {}, { why: `resting at home (health ${Math.round(health)})`, rest: true });
};

const SHEAR_TRIES = 8;
// A homeless night's holes: tried this many spots, each HOLE_STEP on from the last.
// Eight: trial 46 (2027-01-01) had four refused in a wood (leaves over, a cave, water)
// and the run stopped at nightfall.
export const HOLE_SPOTS = 8;
const HOLE_STEP = 8;
// Tries that got wool, spared from the count: a bed wants three, so past six something
// (an observation that left its wool out) is wrong, and they count again.
const SHEAR_GOT_MAX = 6;
// Days it looks for sheep before the run stops for want of a bed.
export const SHEEP_DAYS = 3;
// Planks a bed (3) and a table (4) take, a log making 4.
const BED_WOOD = 7;
// None to shear near (all shorn, trial 23 on the box 2026-12-31: two shears gave two wool,
// then four tries in a row found none): a minute's wait, as a shorn sheep grows its wool
// back eating grass, before the next.
export const SHEAR_WAIT = 1200;
// How far a look for sheep goes: past the shear's own reach of 16.
// The straight line's legs: one walk's length, and how many a day.
export const SHEEP_LEG = 96;
export const SHEEP_LEGS = 16;
// Sheep a day that may run off the points' area without spending a try.
export const RAN_PAST_FREE = 3;
// East, then a quarter round each time the way is shut: south, west, north.
const HEADINGS = [[1, 0], [0, 1], [-1, 0], [0, -1]];

/** A bed made when it has none: three wool (shorn, or from sheep it kills with no shears)
 * and three planks at a crafting table. Trials 17 to 22 (2026-12-31): creepers blew up its
 * bed again and again, and each time the run stopped for want of one. Null when there's
 * no way to one. */
export const bedMakeStep = (obs, st, windingDown = false) => {
  const inv = obs.inv ?? {};
  const pos = obs.pos ?? {};
  const tag = { bedmake: true };
  const wool = Object.entries(inv).reduce((n, [id, c]) => n + (/(^|_)wool$/.test(id) ? c : 0), 0);
  if (wool >= 3) {
    const planks = WOODS.reduce((n, w) => n + (inv[`${w}_planks`] ?? 0), 0);
    if (planks < 3) {
      const log = WOODS.find((w) => (inv[`${w}_log`] ?? 0) > 0);
      if (log) return step("craft", { item: `${log}_planks`, count: 4 }, tag);
      // A log from the trees near, each kind looked for once a day, as a pickaxe's is.
      return woodLook(obs, st, { ...tag, wood: true }, windingDown);
    }
    const table = obs.blocks?.crafting_table ?? st.bm_table;
    if (table) return toBlock(table, pos, tag) ?? step("craft", { item: "bed", count: 1 }, tag);
    // No table near (a blast took the home's): one made and set down, once a run.
    if (st.bm_failed) return null;
    if (inv.crafting_table) return step("place", { block: "crafting_table", at: "ahead" }, { ...tag, station: true });
    if (planks >= 7) return step("craft", { item: "crafting_table", count: 1 }, tag);
    const log = WOODS.find((w) => (inv[`${w}_log`] ?? 0) > 0);
    if (log) return step("craft", { item: `${log}_planks`, count: 4 }, tag);
    return woodLook(obs, st, { ...tag, wood: true }, windingDown);
  }
  // Wool from a sheep: shorn with shears, or else killed (the owner, 2027-01-01: "it
  // doesn't need shears, just kill the sheep").
  if (st.shear_tries >= SHEAR_TRIES) return null;
  // Sheep it couldn't reach are none in sight: trial 61 (2027-01-02) killed one, gave up on
  // the rest across a stream, and waited all day for their wool to grow back.
  if (st.shear_wait && (st.shear_far || !(obs.mobs ?? []).some((m) => m.type === "sheep"))) {
    // By day only, and never as the run winds down: no legs walked in the dark.
    if (windingDown || phase(int(obs.time?.tick ?? 0) || 0) !== "day") return null;
    // No sheep in sight at all: out to look, a new way each time (trial 23's rerun waited
    // out eight tries by sheep it had already shorn, and stopped).
    st.shear_wait = false;
    st.shear_far = false;
    st.shear_from = null;
    // A straight line out, leg after leg, till sheep are in sight: the owner (2027-01-01)
    // "if there's no sheep nearby, it runs in a straight line as fast as possible until it
    // achieves a biome or an area that has a sheep". A leg that can't be walked (an ocean,
    // a cliff) turns it a quarter round. The day's legs used, the day's look is over.
    if ((st.sheep_legs ?? 0) >= SHEEP_LEGS) {
      st.shear_tries = SHEAR_TRIES;
      return null;
    }
    const [dx, dz] = HEADINGS[(st.sheep_heading ?? 0) % 4];
    st.sheep_legs = (st.sheep_legs ?? 0) + 1;
    st.shear_roams += 1;
    if (pos.x !== undefined) return step("go_to", { x: pos.x + dx * SHEEP_LEG, z: pos.z + dz * SHEEP_LEG }, { ...tag, roam: true });
  }
  if (st.shear_wait) {
    const tick = int(obs.time?.tick ?? 0) || 0;
    st.shear_from ??= tick;
    if (mod(tick - st.shear_from, DAY_TICKS) < SHEAR_WAIT) return step("wait", {}, { why: "no sheep with wool near: waiting for it to grow back" });
    st.shear_wait = false;
    st.shear_from = null;
  }
  // Sheep in sight it may not take (shorn, named, a player's) still spend a try when none
  // is taken: only an empty view is left to the line's legs.
  const seen = (obs.mobs ?? []).some((m) => m.type === "sheep");
  return step("shear", {}, { ...tag, seen });
};

// Legs walked a day to look for trees past the collect's reach: trial 39 (2027-01-01, a
// new world) spawned by a lake with none within 32 blocks, looked for each kind once, and
// had no wood at all.
// Trial 52 (a plain with no tree in 32 blocks) walked its three 48-block legs and stopped.
// Now a straight line as for sheep: legs of twice the collect's reach, so no tree along it
// is passed unseen, a quarter round when one can't be walked.
export const WOOD_ROAMS = 16;
export const WOOD_ROAM = 64;
// With a home: out and back by dusk, from legs walked a day.
export const PICK_WOOD_ROAMS = 4;
export const WALK_BLOCK_TICKS = 20;
// West, then a quarter round each time the way is shut: north, east, south.
const WOOD_HEADINGS = [[-1, 0], [0, -1], [1, 0], [0, 1]];

/** Whether today's looks for a bed are spent: the shears' tries, or the legs out to trees. */
const outToday = (st) => st.shear_tries >= SHEAR_TRIES || (st.wood_roams ?? 0) >= WOOD_ROAMS;

/** The next kind of log to look for near; each kind looked for, a walk on to look again. */
const woodLook = (obs, st, tag, windingDown = false, roams = WOOD_ROAMS) => {
  const look = WOODS.find((w) => !st.wood_tried.includes(w));
  if (look) return step("collect", { block: `${look}_log`, count: 2 }, tag);
  const pos = obs.pos ?? {};
  if ((st.wood_roams ?? 0) >= roams || pos.x === undefined) return null;
  // Never walked off in the dark, nor as the run winds down.
  if (windingDown || phase(int(obs.time?.tick ?? 0) || 0) !== "day") return null;
  const [dx, dz] = WOOD_HEADINGS[(st.wood_heading ?? 0) % 4];
  st.wood_roams = (st.wood_roams ?? 0) + 1;
  return step("go_to", { x: pos.x + dx * WOOD_ROAM, z: pos.z + dz * WOOD_ROAM }, { ...tag, wood: false, wood_roam: true });
};

/** A homeless bot's first tools, from its spare hours: a table set down where it is, then
 * a wooden sword and pickaxe, with the bed's planks kept back. Trial 37 (2027-01-01, a new
 * world) spent three days bare-handed and died four times. Null once it has both, or no
 * way to them. */
export const campStep = (obs, st, near = false) => {
  const inv = obs.inv ?? {};
  const pos = obs.pos ?? {};
  const sword = Object.keys(inv).some((id) => /_sword$/.test(id));
  const pick = PICKAXES.some((p) => inv[p]);
  if ((sword && pick) || st.bm_failed) return null;
  const tag = { bedmake: true, wood: true };
  // `near`: only what's at hand, its woodLook's walks and count untouched, and a table far
  // off made again where it stands rather than walked back to.
  const found = obs.blocks?.crafting_table ?? st.bm_table;
  const table = near && found && pos.x !== undefined && dist(pos, found) > CAMP_NEAR ? null : found;
  const planks = WOODS.reduce((n, w) => n + (inv[`${w}_planks`] ?? 0), 0);
  const sticks = inv.stick ?? 0;
  const stickNeed = (sword ? 0 : 1) + (pick ? 0 : 2);
  const need = (table || inv.crafting_table ? 0 : 4) + (sword ? 0 : 2) + (pick ? 0 : 3) + (sticks >= stickNeed ? 0 : 2) + 3;
  if (planks < need) {
    const log = WOODS.find((w) => (inv[`${w}_log`] ?? 0) > 0);
    if (log) return step("craft", { item: `${log}_planks`, count: 4 }, tag);
    if (near) {
      const look = WOODS.find((w) => !st.wood_tried.includes(w));
      return look ? step("collect", { block: `${look}_log`, count: 2 }, tag) : null;
    }
    return woodLook(obs, st, tag);
  }
  if (!table) {
    if (inv.crafting_table) return step("place", { block: "crafting_table", at: "ahead" }, { ...tag, station: true });
    return step("craft", { item: "crafting_table", count: 1 }, tag);
  }
  if (sticks < stickNeed) return step("craft", { item: "stick", count: 4 }, tag);
  return toBlock(table, pos, tag) ?? step("craft", { item: sword ? "wooden_pickaxe" : "wooden_sword", count: 1 }, tag);
};

const isHomeBedId = (id) => /(^|_)bed$/.test(id) && id !== "straw_bed";

/** No home: with a bed in the pack, to the open ground the pack found (homeSpot) and the
 * bed put down there; else a stop. */
const settleStep = (obs, st, windingDown = false) => {
  // Never a straw bed: it sets no respawn, and the pack never takes one as the home.
  const bed = Object.keys(obs.inv ?? {}).find(isHomeBedId);
  if (!bed) {
    const dark = phase(int(obs.time?.tick ?? 0) || 0) !== "day";
    // A sword first, from trees in sight, before the day's look for sheep: trial 65
    // (2027-01-02, a new world) ran bare-handed from the mobs that hit it and died three
    // times on its first day. Never a walk out for wood: that waits for the spare hours.
    const bare = !Object.keys(obs.inv ?? {}).some((id) => /_sword$/.test(id));
    if (!dark && !windingDown && bare && obs.blocks?.log) {
      const arm = campStep(obs, st, true);
      if (arm) return arm;
    }
    const make = bedMakeStep(obs, st, windingDown);
    // After dark only what's done where it stands (a craft, a place) or a few blocks off
    // (its table, to make the bed that night): no chase after sheep or walk to a tree, as
    // trial 33 (2027-01-01) died of.
    const p = obs.pos ?? {};
    const near = make?.verb === "go_to" && !make.roam && !make.wood_roam && p.x !== undefined && Math.hypot(make.args.x - p.x, make.args.z - p.z) <= CAMP_NEAR;
    if (make && !(dark && !windingDown && !near && ["shear", "collect", "go_to"].includes(make.verb))) return make;
    // Out of tries today: tomorrow's look, up to SHEEP_DAYS of them.
    // By day only, and never as the run winds down.
    const day = phase(int(obs.time?.tick ?? 0) || 0) === "day";
    // A night out of holes is waited out where it is, its reflexes fighting or running
    // from what comes: trial 58 (2027-01-01, a new world) had every spot by a lake refused
    // and stopped at dusk, on its first day.
    if (!day && !windingDown && st.sheep_days < SHEEP_DAYS - 1) {
      return step("wait", {}, { why: "no hole dug tonight: waiting out the night where it is" });
    }
    if (day && !windingDown && outToday(st) && st.sheep_days < SHEEP_DAYS - 1) {
      // The day's spare hours on what the bed and its table take: trial 36 (2027-01-01)
      // stood a whole day waiting for the next look, with no wood for either.
      const tools = campStep(obs, st);
      if (tools) return tools;
      const inv = obs.inv ?? {};
      const wood = WOODS.reduce((n, w) => n + (inv[`${w}_planks`] ?? 0) + 4 * (inv[`${w}_log`] ?? 0), 0);
      // A table already down leaves only the bed's own 3.
      const want = obs.blocks?.crafting_table ?? st.bm_table ? 3 : BED_WOOD;
      const look = wood < want ? woodLook(obs, st, { bedmake: true, wood: true }) : null;
      if (look) return look;
      const what = st.shear_tries >= SHEAR_TRIES ? "no sheep" : "no trees";
      return step("wait", {}, { why: `${what} found today: it digs in at dusk and looks again tomorrow` });
    }
    const treeless = (st.wood_roams ?? 0) >= WOOD_ROAMS && st.shear_tries < SHEAR_TRIES;
    const sheared = treeless ? ` (no trees after ${st.wood_roams} walks out to look)` : st.shear_tries ? ` (no wool after ${st.shear_tries} shears: ${st.shear_why})` : "";
    return step("stop", {}, { why: `the bot has no home: give it a bed, or place it one${sheared}` });
  }
  if (!st.settle && obs.home_spot) st.settle = obs.home_spot;
  const spot = st.settle;
  const pos = obs.pos ?? {};
  if (!spot) {
    // None in the pack's reach (trial 76, a forest: stopped with its bed made): by day a
    // straight leg on to look again, a few a run. Its nights are the homeless holes.
    const day = phase(int(obs.time?.tick ?? 0) || 0) === "day";
    const legs = st.settle_legs ?? 0;
    if (day && !windingDown && legs < SETTLE_LEGS && pos.x !== undefined) {
      const [dx, dz] = HEADINGS[legs % 4];
      // A square spiral, each pair of legs longer: same-length legs close back on the start.
      const far = SETTLE_LEG * Math.ceil((legs + 1) / 2);
      st.settle_legs = legs + 1;
      return step("go_to", { x: pos.x + dx * far, z: pos.z + dz * far }, { homeless: true });
    }
    return step("stop", {}, { why: "no open, level ground near for a home" });
  }
  const tag = { settle: true };
  const feet = Math.floor(pos.x) === spot.x && Math.floor(pos.z) === spot.z;
  // Standing in it, the pack won't place there: a step off first.
  // Four off, as a walk ends within 2 of where it was sent.
  if (feet) return step("go_to", { x: spot.x + 4.5, y: spot.y, z: spot.z + 0.5 }, tag);
  if (dist(pos, [spot.x, spot.y, spot.z]) > PLACE_NEAR) return step("go_to", { x: spot.x + 0.5, y: spot.y, z: spot.z + 0.5 }, tag);
  return step("place", { block: bed, at: { x: spot.x, y: spot.y, z: spot.z } }, tag);
};

/** The next step from the last observation. `windingDown`: the timer ran out: home, put
 * things away, then stop. */
export const decide = (obs, st, windingDown = false) => {
  if (st.halt) return step("stop", {}, { why: st.halt });
  if (obs.dead) return step("respawn");
  if (st.leave) return step("leave_mine");
  // By day the pack's hole is a rest: out once healed (its REST_HOLE_HEALTH, REST_UNTIL).
  const shotHole = () => step("hole_up", {}, { shot: true, why: "shot at and hurt: a hole where it is, out of the arrows, to heal" });
  if (st.in_hole) return st.shot_hole ? shotHole() : step("hole_up");
  // A reflex has the body (a flee, a fight), or a verb a lost answer left running: where
  // it ends up is unknown till done, and a step judged from here (a chest in reach) would
  // fail there.
  if (obs.running) return step("wait", {}, { why: `the bot is busy (${obs.running})` });
  // Each retreat once: its tick is the pack's, so a new one reads as new.
  if (obs.shot_at != null && obs.shot_at !== st.shot_seen) {
    st.shot_seen = obs.shot_at;
    st.shot = true;
    // By dusk or dark: the night is spent dug in, not waited out in its range. Trial 75
    // (2027-01-02) waited for dark by its bed while a witch threw potions at it, and died
    // there four times.
    const at = mod(int(obs.time?.tick ?? 0) || 0, DAY_TICKS);
    if (phase(at) !== "day") st.shot_dark = true;
  }
  // Healed (or unread): a later shot starts over.
  if (!(Number(obs.health ?? Number.NaN) < REST_BELOW)) {
    st.shot = false;
    st.shot_holes = 0;
  }
  // Only while the pack's hole would be a rest (its holeDaylight): one begun at dusk is a
  // night's, which the routine's own night decides, and a shot in the dark is forgotten,
  // never dug for hours later.
  const clock = mod(int(obs.time?.tick ?? 0) || 0, DAY_TICKS);
  if (clock < SHOT_FROM || clock >= SHOT_UNTIL) st.shot = false;
  // A dark shot is that night's: forgotten by day.
  else st.shot_dark = false;
  if (st.shot && !windingDown && st.shot_holes < SHOT_HOLES) return shotHole();
  const home = obs.home?.bed;
  if (!Array.isArray(home) || home.length !== 3) {
    // Its things first, by day: trial 23 (2026-12-31) was shot down cutting wood for a new
    // bed, and the wool it had shorn lay where it fell while the run stopped for want of it.
    if (st.recover && !windingDown && phase(int(obs.time?.tick ?? 0) || 0) === "day") return step("recover");
    st.recover = false;
    // No bed to put down, at night: dug in till sunup, not out making one in the dark.
    const night = phase(int(obs.time?.tick ?? 0) || 0);
    if (night === "day") {
      st.homeless_holes = 0;
      st.homeless_moved = 0;
      st.cover_need = false;
      st.cover_tried = [];
      // A new day's look for sheep, the spiral going on from where it got to: trial 35
      // (2027-01-01, a new world) found none in its first day's eight tries and stopped.
      if (st.sheep_night) {
        st.sheep_night = false;
        if (outToday(st)) st.sheep_days += 1;
        st.shear_tries = 0;
        st.shear_got = 0;
        st.wood_roams = 0;
        st.sheep_legs = 0;
        st.ran_past = 0;
      }
    } else st.sheep_night = true;
    const hasBed = Object.keys(obs.inv ?? {}).some((id) => isHomeBedId(id));
    // A few spots tried: trial 33 (2027-01-01) was refused its hole in a ravine, hunted
    // sheep in the dark instead, and died four times. Dug in from dusk, before the night's
    // mobs are about: trial 52 waited out dusk, was chased off every hole it began after
    // dark, and died three times.
    const nowhere = hasBed && !st.settle && !obs.home_spot;
    const holing = (!hasBed || nowhere) && !windingDown && st.homeless_holes < HOLE_SPOTS;
    if (night !== "day" && holing) {
      const pos = obs.pos ?? {};
      // Refused for want of a block to cover it (bare stone, a pack emptied by a death):
      // a little dirt first, once a night, then the hole. Trial 59 (2027-01-01) respawned
      // with nothing on a stony hill.
      const kit = ["dirt", "grass_block"].find((k) => st.cover_need && !(st.cover_tried ?? []).includes(k));
      if (kit) return step("collect", { block: kit, count: 2 }, { homeless: true, cover: kit });
      if (st.homeless_holes > 0 && st.homeless_moved < st.homeless_holes && pos.x !== undefined) {
        st.homeless_moved = st.homeless_holes;
        const [dx, dz] = [[1, 0], [0, 1], [-1, 0], [0, -1]][(st.homeless_holes - 1) % 4];
        // Each spot further on, to 48 (a spiral, no spot twice): trial 39 (2027-01-01) floated in a lake, and 8 blocks
        // on was still water every time.
        const far = HOLE_STEP * Math.min(st.homeless_holes, 6);
        return step("go_to", { x: pos.x + dx * far, z: pos.z + dz * far }, { homeless: true });
      }
      return step("hole_up", {}, { homeless: true });
    }
    return settleStep(obs, st, windingDown);
  }
  if (st.home && dist({ x: home[0], y: home[1], z: home[2] }, st.home) > HOME_MOVED) {
    return step("stop", {}, { why: `its bed at [${st.home.join(", ")}] is gone: place it a new one there` });
  }
  st.home = home;
  const pos = obs.pos ?? {};
  const inv = obs.inv ?? {};
  const tick = int(obs.time?.tick ?? 0) || 0;
  const now = phase(tick);
  // Level with its bed too: trial 42 (2027-01-01) came up short of home in its mine's
  // tunnel, twelve blocks under the bed, took that for home, and failed its sleep there
  // all night.
  const atHome = dist(pos, home) <= HOME_NEAR && Math.abs((pos.y ?? home[1]) - home[1]) <= HOME_RISE;
  const goHome = step("go_to", { x: home[0] + 0.5, y: home[1], z: home[2] + 0.5 });
  const walled = Boolean(obs.home?.wall);
  const shut = obs.home?.wall === "shut";
  const wall = { wall: true };
  // Shut out, any hour (a flee took it past the wall after dark): to the gate, which the
  // bot's walk home goes round the ring to and stops at, then opened from there; in, it is
  // shut again at dusk. Only from the gate: the open's own walk is a straight line.
  const outside = pos.x !== undefined && Math.max(Math.abs(pos.x - home[0] - 0.5), Math.abs(pos.z - home[2] - 0.5)) >= WALL_RADIUS;
  if (shut && outside) return st.at_gate ? step("home_wall", { gate: "open" }, wall) : goHome;
  // Out of the home's wall before anything by day, a recover's walk included.
  if (shut && !windingDown && now === "day") return step("home_wall", { gate: "open" }, wall);
  if (st.in_cave) return { ...goHome, cave: true };
  if (st.recover) {
    // Not out in the dark to where it just died: its things are left.
    if (windingDown || now !== "day") st.recover = false;
    else return step("recover");
  }
  const chests = obs.home?.chests;
  const chestWalk = toChest(obs, pos);
  // Each night's camp is its own: a night that ended in a walk home or a death leaves none.
  if (now === "day") {
    st.camp_placed = false;
    st.camp_tried = false;
  }
  // Shot at by dusk or dark, where it stands: a walk home, to the chest or a wait by a
  // camp bed would all be in its range.
  if (st.shot_dark && !windingDown && now !== "day") return step("hole_up", {}, { why: "shot at by night: dug in, out of its range" });
  if (!windingDown && !st.full && now !== "day" && dist(pos, home) > CAMP_FAR) {
    if (st.camp_placed && !st.camp_tried) return step("sleep", {}, { camp: true });
    if (inv.straw_bed && !st.camp_tried) {
      if (now === "dusk") return step("wait", {}, { why: "night falls far from home: it sleeps out here" });
      return step("place", { block: "straw_bed", at: "ahead" }, { camp: true });
    }
    // Its straw bed refused or slept in short: dug in where it is, not the long walk.
    if (st.camp_tried && st.hole_next && now === "night") return step("hole_up");
  }
  if (windingDown || now !== "day" || st.full) {
    // A rest dusk cut short is over: the next day's is timed from its own start.
    st.rest_from = null;
    // A full pack is put away even when tonight's putting away is done: a mine has
    // filled it since.
    if (chests && (st.full || !st.stored_tonight)) {
      if (chestWalk) return chestWalk;
      if (!atHome && !obs.home?.chest) return goHome;
      return step("deposit", { items: "all_but_kit" });
    }
    if (!atHome) return goHome;
    // Not when its time is up: a run that ends shuts nothing behind it.
    if (walled && !shut && !st.gate_tried && !st.full && !windingDown) return step("home_wall", { gate: "close" }, wall);
    if (st.full) return step("stop", {}, { why: "the pack is full and the home has no chest" });
    if (windingDown) return step("stop", {}, { why: "the time is up: home, things put away" });
    if (now === "night") return st.hole_next ? step("hole_up") : step("sleep");
    return step("wait", {}, { why: "home for the night; waiting for it to fall" });
  }
  const rest = restStep(obs, st, tick, atHome, goHome);
  if (rest) return rest;
  // A home with no chest and one in the pack: down beside the bed, once a day.
  if (atHome && !chests && inv.chest && !st.chest_tried) return step("place", { block: "chest", at: "ahead" }, { settle: true, chest: true });
  // A home not yet walled is gone back to first: trial 11 (2026-12-31) started out at a
  // fight by the bed, went straight to mine, and died three times before building it.
  if (!walled && !atHome && chests && st.wall_refused !== home.join(",") && !st.wall_tried) return { ...goHome, ...wall };
  if (atHome && st.wall_refused !== home.join(",") && !st.wall_tried) {
    // The wall before the armor: a home three zombies can't reach the bed of. Sent each
    // morning once it stands, as a repair: a creeper's hole or its own dig is filled.
    const short = st.wall_need - plain(inv);
    if (short <= 0) return step("home_wall", {}, wall);
    if (chests && st.wall_asked < WALL_ASKS) {
      const walk = toChest(obs, pos);
      return walk ? { ...walk, ...wall } : step("withdraw", { item: "cobblestone", count: Math.min(64, short) }, wall);
    }
    st.wall_tried = true;
  }
  // Begun from home; once begun it goes on by the chest, which can stand out of the bed's
  // reach.
  if ((atHome || st.torch_on) && !st.armor_on) {
    const t = torchStep(obs, st);
    st.torch_on = Boolean(t);
    if (t) return t;
  }
  if (atHome || st.armor_on) {
    // Begun from home (the morning, mostly), never a walk back for it; once begun it goes
    // on by its table, furnace and chest, which can stand out of the bed's reach.
    const a = armorStep(obs, st);
    st.armor_on = Boolean(a);
    if (a) return a;
  }
  // A wooden pickaxe is for the stone only: with cobblestone, sticks and the home's table
  // at hand, a stone one, as wood can't take iron ore (the mine walks home at the first).
  const woodOnly = inv.wooden_pickaxe && !PICKAXES.some((p) => p !== "wooden_pickaxe" && inv[p]);
  // Tried once a day: a better pickaxe is no reason to stop the run.
  if (woodOnly && (atHome || !toBlock(obs.home?.table, pos)) && !st.upgrade_tried && obs.home?.table && cobbleOf(inv) >= 3 && (inv.stick ?? 0) >= 2) {
    const up = { wood: true, upgrade: true };
    return toBlock(obs.home.table, pos, up) ?? step("craft", { item: "stone_pickaxe", count: 1 }, up);
  }
  if (!PICKAXES.some((p) => inv[p])) {
    // Then what one is made of, put away with the rest: trial 27 (2027-01-01) deposited
    // its sticks and 362 cobblestone at dusk, found no pickaxe in the chest next morning,
    // and stopped with nothing to make one with.
    const makings = [(inv.stick ?? 0) < 2 && "stick", ...(cobbleOf(inv) < 3 && (inv.iron_ingot ?? 0) < 3 ? ["cobblestone", "cobbled_deepslate"] : [])].filter(Boolean);
    const left = [...PICKAXES, ...makings].filter((p) => !st.withdrawn.includes(p));
    if (chests && left.length && chestWalk) return chestWalk;
    if (!atHome && !(chests && left.length && obs.home?.chest)) {
      // At its table already, a walk from home's pickaxe step's own making: crafted there.
      // Trial 54 (2027-01-01, a new world) went to its table six blocks from the bed, was
      // sent home from it, and back, twelve times.
      // And out on its line to trees, what it finds there is cut there.
      const here = chests && left.length ? null : pickaxeStep(obs, inv, st);
      const there = here && (here.verb === "craft" || here.verb === "collect" || here.wood_roam);
      return there ? here : goHome;
    }
    if (chests && left.length) return step("withdraw", { item: left[0], count: PICKAXES.includes(left[0]) ? 1 : 3 });
    // From the trees by home (trial 13: its one pickaxe wore out with cobblestone to spare,
    // and the run stopped for want of two sticks, then of the table a creeper took).
    const w = pickaxeStep(obs, inv, st);
    if (w) return w;
    return step("stop", {}, { why: "no pickaxe, and nothing to make one with" });
  }
  if (st.ores.length) {
    const back = st.ores_from;
    const ore = st.ores[0];
    if (!tripFits(tick, back, ore.at)) {
      // Out and back by dusk or not at all, judged before the walk to the mine: a walk
      // there then home again was a loop all afternoon (trial 8, 2026-12-30). Kept for
      // the morning, whose first step walks back to this mine's start.
      if (!atHome) return goHome;
      return step("wait", {}, { why: "too late in the day for an ore trip" });
    }
    if (back && dist(pos, [back.x, 0, back.z]) > HOME_NEAR) {
      // Run off (a flee): the ores' reach was judged from the mine's start.
      return step("go_to", { x: back.x + 0.5, y: back.y, z: back.z + 0.5 }, { why: BACK_TO_MINE });
    }
    return step("mine_to", { ...ore.at });
  }
  const depth = Math.max(0, Math.min(STAIRS_MAX, int(pos.y) - MINE_Y));
  if (mineLength(tick, depth) < MINE_LENGTH_MIN) {
    // Judged before the walk to the site: a mine too late to start is no reason to go.
    if (!atHome) return goHome;
    return step("wait", {}, { why: "too late in the day for another mine" });
  }
  // The sites in turn, one that fell into a cave passed over.
  const n = st.mines + (st.sites_skipped ?? 0);
  const start = site(home, n);
  if (st.at_site !== n && dist(pos, [start.x, 0, start.z]) > HOME_NEAR) {
    return step("go_to", { x: start.x + 0.5, z: start.z + 0.5 }, { site: n });
  }
  const here = { x: Math.floor(pos.x), y: Math.floor(pos.y), z: Math.floor(pos.z) };
  // The side from where the bot stands, as the pack anchors the stair: a walk ends up to
  // HOME_NEAR from the site, so the first lanes' bot is often east or west of home.
  const down = stairs(depth, n, here.x - home[0]);
  // The stair as planned may be up to 3 shorter than judged above: never below the least.
  const length = Math.max(MINE_LENGTH_MIN, mineLength(tick, down));
  return step(
    "strip_mine",
    { dir: mineDir(n), down, length, branch_every: BRANCH_EVERY, branch_len: BRANCH_LEN },
    { start: here },
  );
};

/** What a verb's outcome changes in the routine's state. */
export const learn = (s, answer, st) => {
  const status = answer.status;
  const outcome = String(answer.outcome || answer.why || "");
  const broken = int(answer.broken || 0) || 0;
  st.last_verb = s.verb;
  // A walk that failed well on its way (a stair dug part way up, trial 66) is no fault, a
  // few times running: three such tries stopped a bot climbing home from a mine. Only the
  // fault is skipped; a tagged walk's own handling (a leg's turn, a rest) still runs.
  const crawl =
    s.verb === "go_to" &&
    status !== "done" &&
    !outcome.startsWith("busy with") &&
    !outcome.startsWith("interrupted:") &&
    gained(s, answer) >= WALK_GAIN &&
    (st.crawls ?? 0) < CRAWLS_MAX;
  if (crawl) st.crawls = (st.crawls ?? 0) + 1;
  if (s.verb === "go_to" && status === "done") st.crawls = 0;
  st.at_gate = s.verb === "go_to" && outcome === "at its gate, shut";
  // Out of a cave by the walk home, whose end has home's height: climbs allowed, as the
  // pickaxe is still whole. Its own count, not the walks' faults: one it can't make stops
  // the run saying why.
  if (s.cave && s.verb === "go_to" && !outcome.startsWith("interrupted:") && !outcome.startsWith("busy with")) {
    if (status === "done") {
      st.in_cave = false;
      st.cave_tries = 0;
    } else if (!crawl && (st.cave_tries = (st.cave_tries ?? 0) + 1) >= CAVE_TRIES) st.halt = `it fell into a cave by its mine site and couldn't climb out (${outcome})`;
    return;
  }
  st.walks = s.verb === "go_to" ? st.walks + 1 : 0;
  if (st.walks >= WALKS_MAX) {
    st.halt = `it walked ${st.walks} times in a row and did nothing else: ${s.why || JSON.stringify(s.args)}`;
  }
  if (s.verb === "hole_up") {
    // A reflex still running: the hole is as it was, and it's sent again.
    if (outcome.startsWith("busy with")) {
      st.pause = true;
      return;
    }
    // Its word on where the body is, a cut short night or not. An answer without it (a
    // sidecar blip) is no word: the bot may well still be sealed in.
    if ("hole" in answer) st.in_hole = Boolean(answer.hole);
    // A rest hole by day is no night done and no fault. Each one dug or refused counts; a
    // shot after it (obs.shot_at) asks for another. One cut short is handled as any cut,
    // and one that ran into the dark came out at sunup ("out"), a night done as any.
    if (s.shot) {
      st.shot_hole = st.in_hole;
      if (!st.in_hole) {
        st.shot_holes += 1;
        st.shot = false;
      }
      if (!outcome.startsWith("interrupted:") && !(status === "done" && outcome === "out")) return;
    }
  }
  if (s.wall && outcome.startsWith("busy with")) {
    st.pause = true;
    return;
  }
  if (s.wall && !outcome.startsWith("interrupted:")) {
    learnWall(s, answer, st, status, outcome);
    return;
  }
  if (s.armor && outcome.startsWith("busy with")) {
    // A reflex still had the body: sent again after the wait, no fault.
    st.pause = true;
    return;
  }
  if (s.armor && !outcome.startsWith("interrupted:")) {
    if (s.verb === "withdraw") st.armor_asked.push(String(s.args.item));
    else if (s.verb === "place" && status === "done") st.armor_placed.push(String(s.args.block));
    // Short of something, or a station it can't use: the armor waits for tomorrow, and
    // the day goes to mining as before.
    else if (status !== "done") st.armor_done = true;
    if (status === "done" && s.verb !== "go_to") st.fails = 0;
    return;
  }
  if (s.wood && outcome.startsWith("busy with")) {
    st.pause = true;
    return;
  }
  if (s.upgrade && !outcome.startsWith("interrupted:") && !outcome.startsWith("busy with")) {
    if (s.verb === "craft" || status !== "done") st.upgrade_tried = true;
    return;
  }
  if (s.homeless && status !== "done" && !outcome.startsWith("interrupted:") && !outcome.startsWith("busy with")) {
    // A spot that won't take a hole, or a walk to the next that fell short, is the next
    // spot tried, never a fault: three of them stopped the run short of the fourth.
    if (s.verb === "hole_up") {
      st.homeless_holes += 1;
      if (/needs a plain block/.test(outcome)) st.cover_need = true;
    }
    if (s.cover) st.cover_tried = [...(st.cover_tried ?? []), s.cover];
    return;
  }
  // Dirt in the pack: the hole can be covered, at the next spot on from where the
  // collect left it.
  if (s.cover && status === "done") {
    st.cover_need = false;
    st.cover_tried = [];
    return;
  }
  // A table it set down and lost (a creeper, a player): forgotten, so the next try makes
  // another instead of walking back to craft at nothing until the run stops.
  if (s.bedmake && s.verb === "craft" && /needs a crafting table/.test(answer.why ?? outcome)) st.bm_table = null;
  if (s.station && s.verb === "place" && !outcome.startsWith("interrupted:")) {
    if (outcome.startsWith("busy with")) {
      st.pause = true;
      return;
    }
    const at = answer.at;
    if (status !== "done") st.bm_failed = true;
    else if (at && Number.isFinite(at.x)) st.bm_table = [at.x, at.y, at.z];
    if (status === "done") st.fails = 0;
    return;
  }
  if (s.bedmake && s.verb === "shear" && !outcome.startsWith("interrupted:")) {
    if (outcome.startsWith("busy with")) {
      st.pause = true;
      return;
    }
    // A try that got no wool counts, a sheep found or not: no sheep near is no reason to
    // stop yet. One that got some doesn't: a kill gives one wool, and trial 30
    // (2027-01-01) used its eight tries on two kills and six chases that timed out.
    // None in sight isn't a try either: the straight line's legs count those.
    // Nor one that ran off the area its points were sent for, a few a day: sent again, the
    // points come centered where the bot is now. Past that it counts, so a sheep drifting
    // back and forth over the edge out of reach can't hold the bot all day.
    const ranPast = outcome.startsWith("the sheep ran past") && (st.ran_past = (st.ran_past ?? 0) + 1) <= RAN_PAST_FREE;
    const none = (outcome.startsWith("no sheep") && !s.seen) || ranPast;
    if (!none && (!(Number(answer.count) > 0) || ++st.shear_got > SHEAR_GOT_MAX)) st.shear_tries += 1;
    st.shear_why = outcome || status;
    st.shear_wait = outcome.startsWith("no sheep");
    st.shear_far = /(can't be reached|will grow wool soon)$/.test(outcome);
    st.fails = 0;
    return;
  }
  if (s.camp && s.verb === "place" && !outcome.startsWith("interrupted:")) {
    if (outcome.startsWith("busy with")) {
      st.pause = true;
      return;
    }
    // Not placed: the night is the walk home, as without one.
    if (status === "done") st.camp_placed = true;
    else st.camp_tried = true;
    return;
  }
  if (s.camp && s.verb === "sleep" && outcome.startsWith("busy with")) {
    st.pause = true;
    return;
  }
  if (s.camp && s.verb === "sleep" && status !== "done" && !outcome.startsWith("interrupted:")) st.camp_tried = true;
  if (s.chest && s.verb === "place" && !outcome.startsWith("interrupted:")) {
    if (outcome.startsWith("busy with")) {
      st.pause = true;
      return;
    }
    st.chest_tried = true;
    if (status === "done") st.fails = 0;
    return;
  }
  if (s.settle && s.verb === "place" && !outcome.startsWith("interrupted:") && !outcome.startsWith("busy with")) {
    // Down: the observation's home is the bed from now on. Refused twice: a stop with why,
    // as a walk round and round a spot it can't use is no help.
    if (status === "done") {
      st.settle = null;
      st.settle_fails = 0;
      st.fails = 0;
      // Its stations out here are the old home's now: a later loss starts over.
      st.bm_table = null;
      st.bm_failed = false;
    } else if (++st.settle_fails >= 2) st.halt = `it couldn't put its bed down: ${outcome}`;
    return;
  }
  if (s.torch && !outcome.startsWith("interrupted:")) {
    if (outcome.startsWith("busy with")) {
      st.pause = true;
      return;
    }
    // None of it a fault. A corner lit is done for the day, counted or not (one the pack
    // didn't count would be lit again till the coal ran out); a spot that won't take one
    // is passed by for the next height or corner; a walk or a craft that fails leaves the
    // torches for tomorrow, and a chest without it, for what the day brings.
    if (s.verb === "place") {
      const [x, , z] = String(s.corner).split(",");
      if (status === "done") st.torch_lit.push(`${x},${z}`);
      else st.torch_tried.push(String(s.corner));
    } else if (s.verb === "withdraw") st.torch_asked.push(String(s.args.item));
    else if (status !== "done") st.torch_done = true;
    if (s.verb === "go_to") st.at_site = -1;
    if (status === "done") st.fails = 0;
    return;
  }
  if (s.rest && s.verb === "eat" && !outcome.startsWith("interrupted:")) {
    if (outcome.startsWith("busy with")) {
      st.pause = true;
      return;
    }
    // A meal that won't go down (none left, the game refused it) is no fault: the rest
    // is given up for today, as a wait unfed heals nothing.
    if (status === "done") st.fails = 0;
    else st.rest_done = true;
    return;
  }
  // A leg of the line to the sheep that couldn't be walked (an ocean, a cliff): a quarter
  // round for the next. Never a fault.
  if (s.roam && s.verb === "go_to" && !outcome.startsWith("interrupted:")) {
    if (outcome.startsWith("busy with")) st.pause = true;
    else if (status !== "done") st.sheep_heading = ((st.sheep_heading ?? 0) + 1) % 4;
    return;
  }
  // Walked on to new trees: every kind is looked for again there, and a walk that fell
  // short is still a new place to look, never a fault.
  if (s.wood_roam && !outcome.startsWith("interrupted:")) {
    if (outcome.startsWith("busy with")) st.pause = true;
    else {
      st.wood_tried = [];
      if (status !== "done") st.wood_heading = ((st.wood_heading ?? 0) + 1) % 4;
    }
    return;
  }
  if (s.wood && s.verb === "place" && status === "done") st.wood_placed = true;
  // A table the game took and didn't place (trial 71, fresh from placing its bed: three in a
  // row stopped the run): a step aside and tried again from there, no fault, a few a day.
  if (s.wood && s.verb === "place" && status !== "done" && !outcome.startsWith("interrupted:") && !outcome.startsWith("busy with")) {
    st.table_fails = (st.table_fails ?? 0) + 1;
    if (st.table_fails <= TABLE_ASIDES) {
      st.table_aside = true;
      return;
    }
  }
  if (s.wood && s.verb === "collect" && !outcome.startsWith("interrupted:")) {
    // None of that kind in reach is no fault: the next kind is looked for.
    // Broken but none picked up (lost, or a full pack) counts as none: no stripping the
    // trees round home for logs that never arrive.
    const picked = int(answer.picked?.[String(s.args.block)] ?? 0) || 0;
    if (status !== "done" || picked < 1) st.wood_tried.push(String(s.args.block).replace(/_log$/, ""));
    else st.fails = 0;
    return;
  }
  if (outcome.startsWith("interrupted:")) {
    // A reflex took the body (fleeing a creeper, eating, fighting back): no fault, and it
    // may have run off. Wait, walk back to the site, and dig to the same ore again; a mine
    // cut short is left, as its stair is dug (seen on the box, 2026-12-30: three flees
    // from one creeper stopped the routine).
    st.pause = true;
    st.at_site = -1;
    // Run off from home: armor waits until it's back by the bed.
    st.armor_on = false;
    st.torch_on = false;
    st.interrupts += 1;
    if (st.interrupts >= INTERRUPTS_MAX) st.halt = `reflexes keep cutting in: ${outcome}`;
    if (s.verb === "strip_mine" || s.verb === "mine_to") {
      // It dug before the cut: tonight's putting away is still to come.
      st.stored_tonight = false;
      st.withdrawn = [];
      st.blocks += broken;
      st.emptied = st.emptied && !broken;
      st.leave = Boolean(answer.way_out);
    }
    if (s.verb === "strip_mine") st.mines += 1;
    // Cut short inside the mine it went back into: out its way, then back again.
    if (s.verb === "recover") st.leave = Boolean(answer.way_out);
    return;
  }
  if (s.verb === "recover") {
    if (outcome.startsWith("busy with")) {
      st.pause = true;
      return;
    }
    // Once only, got or not: a walk it can't make is no fault, and things left lying
    // aren't worth a second death. Ended down a mine, it climbs out its way first.
    st.recover = false;
    st.leave = Boolean(answer.way_out);
    if (status === "done") st.interrupts = 0;
    return;
  }
  if (s.verb === "leave_mine") {
    // A reflex still running (the creeper followed): it never started, so the way out is
    // tried again after the wait, not lost to a walk that can't climb.
    if (outcome.startsWith("busy with")) {
      st.pause = true;
      return;
    }
    // Out, or stuck on its own stair: either way the next step is a walk, and one stuck
    // the same way counts its fails there.
    st.leave = false;
    if (status !== "done") fail(st, outcome);
    return;
  }
  // Walks don't count: a cut dig, a walk back and the dig cut again is the loop.
  if (status === "done" && s.verb !== "go_to") st.interrupts = 0;
  // A site it can't walk to (a sand pit there, trial 69): the next site, no fault; a run of
  // them, though, is one each, so nowhere to mine still stops it.
  if (s.verb === "go_to" && s.site != null && s.site >= 0 && status !== "done" && !outcome.startsWith("interrupted:") && !outcome.startsWith("busy with")) {
    st.site_walks_failed = (st.site_walks_failed ?? 0) + 1;
    if (st.site_walks_failed <= SITE_WALK_SKIPS) {
      st.sites_skipped = (st.sites_skipped ?? 0) + 1;
      return;
    }
  }
  if (s.verb === "strip_mine" && status === "done") st.site_walks_failed = 0;
  if (s.why === BACK_TO_MINE && status !== "done") {
    // Stuck in the mine's tunnel or on the way: those ores are left, not a fault.
    st.ores = [];
    st.ores_from = null;
    return;
  }
  if (status === "done") {
    // A walk is no progress in itself: mines that keep failing, each at its own site, or
    // a craft that fails between walks to the chest and the bed, still add up.
    if (s.verb !== "go_to") st.fails = 0;
  } else if (!crawl && !(s.verb === "mine_to" && status === "refused") && s.verb !== "withdraw") {
    // An ore the pack won't plan a way to is skipped, and a pickaxe the chest hasn't is
    // the next kind asked for: neither is a fault.
    fail(st, outcome || status);
  }
  if (s.verb === "withdraw") st.withdrawn.push(String(s.args.item));
  // A wood craft toward a pickaxe makes none: the chest's pickaxes aren't asked again.
  else if (["strip_mine", "mine_to", "craft"].includes(s.verb) && !s.wood) st.withdrawn = [];
  // Any other walk (home, mostly) leaves the site: the next mine walks back to it.
  if (s.verb === "go_to" && status === "done") st.at_site = s.site ?? -1;
  // A site walk that ended far under home's level fell into a cave on the way: no mine
  // there, the next site instead. Trial 56 (2027-01-01, a new world) fell 25 blocks at its
  // fourth site, mined from the cave's floor, wore its pickaxe out there and was stuck.
  const fell = Array.isArray(st.home) && Number(answer.at?.y) < st.home[1] - SITE_BELOW;
  if (s.verb === "go_to" && status === "done" && s.site != null && s.site >= 0 && fell) {
    st.at_site = -1;
    st.sites_skipped = (st.sites_skipped ?? 0) + 1;
    st.in_cave = true;
  }

  // A working day: tonight's putting away is still to come.
  if (s.verb === "strip_mine" || s.verb === "mine_to") st.stored_tonight = false;
  if (s.verb === "sleep" && status !== "done") {
    // A night with a mob about or players up is waited out, not a fault; a bed that won't
    // work is one, so it stops in time rather than try all night.
    if (["mob", "players", "woken"].some((w) => outcome.includes(w))) st.fails = 0;
    st.hole_next = true;
    st.pause = true;
  } else if (s.verb === "respawn" && status === "done") {
    // Somewhere new (its spawn): tonight's holes are tried again from there.
    st.homeless_holes = 0;
    st.cover_tried = [];
    st.homeless_moved = 0;
    // Back by its bed: out of any cave.
    st.in_cave = false;
    st.cave_tries = 0;
    st.shot = false;
    st.shot_hole = false;
    st.shot_holes = 0;
    st.shot_dark = false;
    // Back at the bed, its kit restored: any site walk is to start again.
    st.deaths += 1;
    st.at_site = -1;
    st.leave = false;
    st.in_hole = false;
    st.hole_next = false;
    st.armor_on = false;
    st.torch_on = false;
    // Back at the home bed: the straw one it left is no use from here.
    st.camp_placed = false;
    st.camp_tried = false;
    st.recover = Boolean(answer.drops);
    if (st.deaths >= DEATHS_MAX) st.halt = `it died ${st.deaths} times: somewhere safer, or armor and torches first`;
  } else if (s.verb === "deposit") {
    if (outcome === "the chest is full") st.halt = "the chests are full: give the home another chest";
    // Its chest out of reach from where the walk home ended, joined to another: each
    // night would fail the same way.
    else if (CHEST_LASTING.some((c) => outcome.startsWith(c))) st.halt = `it can't put things away: ${outcome}`;
    // A blip: tried again, and the fail count stops it if it lasts.
    else if (status !== "done" && outcome !== "nothing to put away") return;
    st.emptied = true;
    st.stored_tonight = true;
    st.full = false;
  } else if (s.verb === "sleep" && status === "done") {
    st.stored_tonight = false;
    st.armor_done = false;
    st.armor_asked = [];
    st.armor_placed = [];
    st.wood_tried = [];
    // Yesterday's line walked: a new way tomorrow.
    if (st.wood_roams) st.wood_heading = ((st.wood_heading ?? 0) + 1) % 4;
    st.wood_roams = 0;
    st.wood_placed = false;
    st.table_fails = 0;
    st.upgrade_tried = false;
    st.rest_done = false;
    st.rest_from = null;
    st.torch_tried = [];
    st.torch_lit = [];
    st.torch_walked = "";
    st.torch_asked = [];
    st.torch_done = false;
    st.torch_on = false;
    st.chest_tried = false;
    st.camp_placed = false;
    st.camp_tried = false;
    st.wall_tried = false;
    st.wall_asked = 0;
    st.gate_tried = false;
  } else if (s.verb === "hole_up") {
    // Out at sunup is a night done; a hole it couldn't dig or leave is a fault, and the
    // next night starts with the bed again.
    st.hole_next = false;
    st.shot_dark = false;
    if (status === "done") {
      st.stored_tonight = false;
      st.armor_done = false;
      st.armor_asked = [];
      st.armor_placed = [];
      st.wood_tried = [];
      // Yesterday's line walked: a new way tomorrow. Not a homeless hole's: its new day
      // counts the treeless day first, and resets the legs itself.
      if (!s.homeless) {
        if (st.wood_roams) st.wood_heading = ((st.wood_heading ?? 0) + 1) % 4;
        st.wood_roams = 0;
      }
      st.wood_placed = false;
      st.table_fails = 0;
      st.upgrade_tried = false;
      st.rest_done = false;
      st.rest_from = null;
      st.torch_tried = [];
      st.torch_lit = [];
      st.torch_walked = "";
      st.torch_asked = [];
      st.torch_done = false;
      st.torch_on = false;
      st.chest_tried = false;
      st.camp_placed = false;
      st.camp_tried = false;
    st.torch_on = false;
      st.wall_tried = false;
      st.wall_asked = 0;
      st.gate_tried = false;
    }
    else st.pause = true;
  } else if (s.verb === "strip_mine") {
    st.mines += 1;
    st.blocks += broken;
    st.emptied = st.emptied && !broken;
    if (outcome === "inventory full") {
      if (!broken && st.emptied) st.halt = "the pack is full and putting away didn't empty it";
      st.full = true;
    }
    const ores = (Array.isArray(answer.ores) ? answer.ores : []).filter(
      // One no whole day could fit would have it wait at home every afternoon.
      (o) => WANTED_ORES.has(o?.block) && reachable(s.start, o.at) && tripFits(0, s.start, o.at),
    );
    st.ores = ores.slice(0, ORE_TRIPS);
    st.ores_from = s.start;
  } else if (s.verb === "mine_to") {
    st.ores.shift();
    st.blocks += broken;
    st.emptied = st.emptied && !broken;
    if (answer.reached) st.ores_dug += 1;
    if (outcome === "inventory full") {
      st.full = true;
      st.ores = [];
    }
  }
};

/** What a wall step's outcome teaches: never a fault, but for a gate that won't open,
 * which leaves the bot shut in. */
const learnWall = (s, answer, st, status, outcome) => {
  const key = Array.isArray(st.home) ? st.home.join(",") : "";
  if (s.verb === "withdraw") {
    st.wall_asked += 1;
    return;
  }
  if (s.verb === "go_to") {
    if (status !== "done") st.wall_tried = true;
    return;
  }
  const gate = s.args?.gate;
  if (gate === "open") {
    // The pack's record says shut until it's open: the next observation shows which.
    if (status !== "done" && !outcome.startsWith("nothing to open") && !outcome.startsWith("no wall")) {
      fail(st, `its gate won't open: ${outcome}`);
      st.pause = true;
    }
    return;
  }
  if (gate === "close") {
    if (status !== "done") st.gate_tried = true;
    return;
  }
  if (status === "done" || answer.walled) {
    // Built or whole: no more till tomorrow's look.
    st.wall_tried = true;
    st.wall_need = 0;
  } else if (status === "refused") {
    // Only the ground or the home's own blocks rule it out for good.
    if (answer.lasting) st.wall_refused = key;
    else st.wall_tried = true;
  } else if (answer.need && st.wall_asked < WALL_ASKS) {
    st.wall_need = int(answer.need);
  } else {
    st.wall_tried = true;
  }
};

/** How much nearer its goal a walk ended than it began (`s.from`, set as it was sent). */
const gained = (s, answer) => {
  const to = s.args ?? {};
  const a = answer.at;
  if (!s.from || !a || !Number.isFinite(Number(to.x)) || !Number.isFinite(Number(a.x))) return 0;
  const d = (p) => Math.hypot(p.x - to.x, to.y === undefined ? 0 : p.y - to.y, p.z - to.z);
  return d(s.from) - d(a);
};

const fail = (st, why) => {
  st.fails += 1;
  st.fail_why = String(why).slice(0, 160);
};

/** The status route's tally. */
export const tally = (st) => ({ mines: st.mines, blocks: st.blocks, ores_dug: st.ores_dug, deaths: st.deaths });
