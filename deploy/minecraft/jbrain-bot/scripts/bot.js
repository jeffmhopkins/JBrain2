// The bot's body (docs/plans/MINECRAFT_BOT_PLAN.md §B0, §B1a, §B1b): one Mojang SimulatedPlayer,
// driven by `scriptevent jb:bot {json}` from the server console and answering with one
// `[jbrain] {"ev":"bot",…}` line per outcome. Beta script modules, so this pack goes
// only into a test world with Beta APIs on; the stable jbrain pack never depends on it.
// The rules are in bot_rules.js; this file only drives the game with them.
import { BlockVolume, Direction, GameMode, ItemStack, ScriptEventSource, system, world } from "@minecraft/server";
import { spawnSimulatedPlayer } from "@minecraft/server-gametest";
import * as R from "./bot_rules.js";
import * as Routine from "./routine.js";

// Every line goes through JSON.stringify, so no text reaches the console unescaped.
const emit = (ev) => console.log(`[jbrain] ${JSON.stringify(ev)}`);
// The verbs sent and not yet answered, by id, and the last answer to one: what the
// routine's next `plan` learns from (its own word, never one passed back through the
// backend, which a console line couldn't hold with a mine's ores).
const issued = new Map();
// Verbs taken since this load, and which load this is: a push reloads the pack, which
// starts the count over, so a plan's step is matched by both. By op: a verb of another's
// sent between (the owner's `say`) is never taken for the routine's step.
let sentSeq = 0;
const sentBy = new Map();
const finalBy = new Map();
const LOAD = `${Date.now().toString(36)}${Math.floor(Math.random() * 1e9).toString(36)}`;
const reply = (id, status, fields) => {
  if (id && issued.has(id) && ["done", "failed", "refused"].includes(status)) {
    const was = issued.get(id);
    finalBy.set(was.op, { seq: was.seq, answer: { status, ...fields } });
    issued.delete(id);
  }
  emit(R.botLine(id, status, fields));
};
// The routine's state (routine.js), kept on the world: a pack push mid-run reloads the
// scripts, and the run carries on where it was.
const ROUTINE = "jb:routine";
const ISSUED_MAX = 32;

// The bot is known by its entity id, never its name or a tag, which an operator could
// copy with /tag or a renamed player. The id outlives a script reload; the handle doesn't.
const BOT_ID = "jb:bot:id";
// Its inventory, kept across a despawn and a death (B0 saw a fresh body come back empty).
const BOT_INV = "jb:bot:inv";
// The blocks it placed, as [x, y, z, dim, typeId]: the only doors, chests, furnaces and
// the like it may use.
const BOT_PLACED = "jb:bot:placed";
const PLACED_MAX = 64;

let bot;
let task;
// The way out of the last mine cut short, for leave_mine: { spots, dim }.
let wayOut;
// The hole the bot is in for the night, once it's down it: { plan, dim }.
let hole;
let died;
// What the last death left on the ground, read at respawn from what it lost: { kinds,
// way, dim }. `way` is the way out of a dig it died in, the way back to its things.
let lostKit;
// Its own drops for recover: { ids, at, dim, way }. Only these item entities, never
// anything else lying there (another player's drops).
let drops;
let area;
let lastSay;
let scanAt = 0;
const notable = {};
const recentBreaks = [];
// Protected points (§B1 "No griefing"), sent by the backend before each collect. Kept in
// memory only: after a reload collect waits for the next send rather than trusting a copy.
// `center` is the spot the loaded set was sent for; outside its window it says nothing.
const protect = { points: [], pending: [], loaded: false, loadedAt: -Infinity, center: null, pendingCenter: null };
// Per reflex kind: until when a kind that couldn't start (eat with no food) isn't tried.
const reflexQuietUntil = {};
// The last hit the bot took from an entity, for the defend reflex: { tick, by }.
let lastHurt;
// The tick a shooter last sent it running (reflexes): the routine's obs.shot_at.
let shotAt;

const live = () => {
  if (!bot) return undefined;
  try {
    if (bot.isValid && bot.id === world.getDynamicProperty(BOT_ID)) return bot;
  } catch {
    // An entity that went away mid-read reads as no bot.
  }
  return undefined;
};

const inventory = (b) => b.getComponent("minecraft:inventory")?.container;

const slots = (b) => {
  const inv = inventory(b);
  const out = [];
  for (let i = 0; inv && i < inv.size; i++) {
    const it = inv.getItem(i);
    if (it) out.push({ slot: i, typeId: it.typeId, amount: it.amount });
  }
  return out;
};

const counts = (b) => {
  const have = new Map();
  for (const s of slots(b)) {
    const id = s.typeId.replace(/^minecraft:/, "");
    have.set(id, (have.get(id) ?? 0) + s.amount);
  }
  return have;
};

// B1a's box check: whether a SimulatedPlayer answers this component. If it doesn't, the
// observation's hunger is null and the eat reflex says once that it can't see hunger.
const HUNGER = "minecraft:player.hunger";
let hungerUnread = false;
const hunger = (b) => {
  try {
    return b.getComponent(HUNGER)?.currentValue;
  } catch {
    return undefined;
  }
};

const healthOf = (b) => b.getComponent("minecraft:health")?.currentValue ?? 0;

const nearby = (b) => {
  const pos = b.location;
  const mobs = [];
  for (const e of b.dimension.getEntities({ location: pos, maxDistance: R.MOB_RANGE })) {
    if (["minecraft:item", "minecraft:xp_orb", "minecraft:player"].includes(e.typeId) || e.id === b.id) continue;
    // A sheep passed over isn't one the routine waits by: it walks on to look for others.
    if (e.typeId === "minecraft:sheep" && shunned(e, system.currentTick)) continue;
    mobs.push({ typeId: e.typeId, d: R.dist(pos, e.location), nameTag: e.nameTag });
  }
  // Sheep are seen further off: the bed waits on them, and trial 50 walked its legs past
  // sheep 40 blocks away without a look.
  for (const e of b.dimension.getEntities({ type: "minecraft:sheep", location: pos, maxDistance: R.SHEEP_SIGHT })) {
    const d = R.dist(pos, e.location);
    if (d > R.MOB_RANGE && !shunned(e, system.currentTick)) mobs.push({ typeId: e.typeId, d, nameTag: e.nameTag });
  }
  const players = world
    .getAllPlayers()
    .filter((p) => p.id !== b.id && p.dimension?.id === b.dimension.id)
    .map((p) => ({ name: p.name, d: R.dist(pos, p.location) }))
    .filter((p) => p.d <= R.PLAYER_RANGE);
  return { mobs, players };
};

const observe = (b) => {
  const health = b.getComponent("minecraft:health");
  const held = inventory(b)?.getItem(b.selectedSlotIndex);
  return R.observation({
    pos: b.location,
    dim: b.dimension.id,
    view: b.getViewDirection(),
    health: health?.currentValue ?? 0,
    hunger: hunger(b),
    time: world.getTimeOfDay?.(),
    held: held?.typeId,
    items: slots(b),
    worn: worn(b),
    blocks: notable,
    home: withGate(b, R.homeOf(placedSpots(b), b.dimension.id)),
    ...nearby(b),
  });
};

/** The home with its wall's gate as the bot left it, the routine's word on the wall: its
 * own memory starts again with every run, and the world's doesn't. */
const withGate = (b, home) => {
  const gate = home ? gateState(b, home.bed) : undefined;
  return gate ? { ...home, wall: gate } : home;
};

const at = (b) => {
  const { x, y, z } = b.location;
  return { x, y, z };
};

// ---- the kept inventory and the ticking area ------------------------------------------

// ---- armor ---------------------------------------------------------------------------

const equipment = (b) => {
  try {
    return b.getComponent("minecraft:equippable");
  } catch {
    return undefined;
  }
};

/** What it wears, by armor slot: { Head: "minecraft:iron_helmet" }. */
const worn = (b) => {
  const eq = equipment(b);
  const out = {};
  if (!eq) return out;
  for (const slot of R.ARMOR_SLOTS) {
    try {
      const it = eq.getEquipment(slot);
      if (it) out[slot] = it.typeId;
    } catch {
      // A slot this build won't read is left bare.
    }
  }
  return out;
};

// How often it checks its pack for armor to put on: whatever brought a piece in (a
// pickup, a craft, a withdraw, a respawn's kit), it is worn within a second.
const WEAR_EVERY = 20;
let wornAt = 0;

/** Puts on the best armor it carries, the piece it had on going back into the pack. */
const wearBest = (b) => {
  const eq = equipment(b);
  const inv = inventory(b);
  if (!eq || !inv) return;
  for (const { slot, from } of R.armorToWear(slots(b), worn(b))) {
    const piece = inv.getItem(from);
    if (!piece) continue;
    let off;
    try {
      off = eq.getEquipment(slot);
      eq.setEquipment(slot, piece);
    } catch {
      continue;
    }
    inv.setItem(from, undefined);
    if (off) {
      const rest = inv.addItem(off);
      if (rest) b.dimension.spawnItem(rest, b.location);
    }
  }
};

const keepInventory = (b) => {
  // Worn armor too, in slots below 0 (-1 for the first armor slot): a despawn or a death
  // takes it with the rest. Only its id, as for the rest, so it comes back undamaged.
  const on = Object.entries(worn(b)).map(([slot, typeId]) => ({ slot: -1 - R.ARMOR_SLOTS.indexOf(slot), typeId, amount: 1 }));
  const packed = R.packInventory([...slots(b), ...on]);
  if (world.getDynamicProperty(BOT_INV) !== packed) world.setDynamicProperty(BOT_INV, packed);
};

/** Puts the kept inventory back into an empty body, a tick on (a fresh body's inventory
 * isn't ready the tick it spawns). Returns how many stacks it will put back. */
const restoreInventory = (b) => {
  const kept = R.unpackInventory(world.getDynamicProperty(BOT_INV) ?? "[]");
  if (!kept.length) return 0;
  system.run(() => {
    const inv = inventory(b);
    if (!inv || slots(b).length) return;
    for (const s of kept) {
      try {
        const armorSlot = R.ARMOR_SLOTS[-1 - s.slot];
        if (armorSlot) equipment(b)?.setEquipment(armorSlot, new ItemStack(s.typeId, s.amount));
        else if (s.slot >= 0) inv.setItem(s.slot, new ItemStack(s.typeId, s.amount));
      } catch {
        // An item this build no longer knows is lost rather than stopping the spawn.
      }
    }
  });
  return kept.length;
};

const command = (dimension, line) => {
  try {
    dimension.runCommand(line);
    return true;
  } catch {
    return false;
  }
};

// A command the game ran, not only parsed: runCommand returns a count of 0 for one it
// refused, such as a ticking area it won't add.
const ran = (dimension, line) => {
  try {
    return (dimension.runCommand(line)?.successCount ?? 1) > 0;
  } catch {
    return false;
  }
};

// After a refused add (all ten areas in use), when to try again: not every tick.
const AREA_RETRY_TICKS = 100;
let areaRetryAt = 0;
// A name the game refused: one it holds that the pack lost track of, so the next try
// takes the other.
let areaRefused;

const followArea = (b) => {
  const pos = { ...b.location, dim: b.dimension.id };
  if (!R.areaNeedsMove(area, pos) || system.currentTick < areaRetryAt) return;
  let name = R.areaNext(area);
  if (name === areaRefused && !area) name = R.AREA_NAMES.find((n) => n !== name);
  if (!ran(b.dimension, R.areaAdd(pos, name))) {
    areaRefused = name;
    areaRetryAt = system.currentTick + AREA_RETRY_TICKS;
    return;
  }
  areaRefused = undefined;
  if (area) command(world.getDimension(area.dim), R.areaRemove(area.name));
  area = { ...pos, name };
};

/** Removes the bot's areas: the one it has, or both names when it knows of none (a
 * fresh pack, where a last run's area may be left). */
const DIMENSIONS = ["minecraft:overworld", "minecraft:nether", "minecraft:the_end"];
const dropArea = (b) => {
  if (area) command(world.getDimension(area.dim), R.areaRemove(area.name));
  else if (b) {
    // A remove acts in the dimension it runs in, and a last body may have been anywhere.
    for (const id of DIMENSIONS) {
      let dim;
      try {
        dim = world.getDimension(id);
      } catch {
        continue;
      }
      for (const name of R.AREA_NAMES) command(dim, R.areaRemove(name));
    }
  }
  area = undefined;
};

// ---- walking --------------------------------------------------------------------------

const standAt = (dimension, col) => {
  const x = Math.floor(col.x);
  const z = Math.floor(col.z);
  let top;
  try {
    top = dimension.getTopmostBlock({ x, z });
  } catch {
    return null;
  }
  if (!top) return null;
  const idAt = (y) => (y === top.location.y ? top.typeId : dimension.getBlock({ x, y, z })?.typeId);
  // A column far off, not loaded yet: the game hands back its top, and reading it throws
  // (trial 74: a walk home from 114 blocks out, refused three times as it began). Unknown,
  // as an unread top is.
  try {
    return R.standingY(top.location.y, idAt);
  } catch {
    return null;
  }
};

/** The nearest spot for a home on open ground (bot_rules homeSpot), or null. */
const homeSpotNear = (b) => {
  const d = b.dimension;
  const groundAt = (x, z) => {
    try {
      const top = d.getTopmostBlock({ x, z });
      if (!top) return null;
      if (!R.isCover(top.typeId)) return { y: top.location.y, id: top.typeId };
      const under = d.getBlock({ x, y: top.location.y - 1, z });
      return under ? { y: top.location.y - 1, id: under.typeId } : null;
    } catch {
      return null;
    }
  };
  // As placeCheck and the gateway refuse them, for the bed and its head.
  // The window only once points were sent: the backend sends them before each step, the
  // place included, not before a plan.
  const wall = wallRecord();
  const points = protectedPoints(b);
  const allowed = (spot) => {
    const at = { ...spot, dim: d.id };
    if (protect.loaded && !R.inWindow(protect.center, at)) return false;
    return !R.isProtected(at, points) && !(wall?.dim === d.id && R.inGateway(wall, spot));
  };
  return R.homeSpot(b.location, groundAt, allowed);
};

/** What lies in every column a direct move sweeps next, and whether its target stands on a
 * hazard. */
const lookAhead = (b, to) => {
  const pos = b.location;
  const y = R.feetY(pos.y);
  const read = (col) => R.aheadOf((dy) => b.dimension.getBlock({ x: col.x, y: y + dy, z: col.z })?.typeId);
  const ahead = R.aheadAll(R.sweptColumns(pos, to).map(read));
  const under = b.dimension.getBlock({ x: Math.floor(to.x), y: Math.floor(to.y) - 1, z: Math.floor(to.z) })?.typeId;
  const here = read({ x: Math.floor(pos.x), z: Math.floor(pos.z) });
  return { ahead, targetHazard: R.isHazard(under), deepHere: Boolean(here.deep) };
};

/** Why the bot may not dig `loc` to climb, or null if it may: B1a's rules for any break
 * (natural, unprotected, inside the window the points were sent for, and a tool that gets
 * its drop) and climbRefusal's. With `hand`, soft stone is dug bare-handed, its drop lost:
 * a hop's last try, where the alternative is standing stuck at the bottom of a pit (the
 * box, 2027-01-01: a new body spent its first day in a stone hollow by its spawn). */
const climbBlocked = (b, loc, hand = false) => {
  const block = b.dimension.getBlock(loc);
  const id = block?.typeId;
  // Its own water too: a swamp's roots often stand in it, and dug they leave a source.
  if (block?.isWaterlogged) return "it holds water";
  const near = R.FACES.map(([dx, dy, dz]) => b.dimension.getBlock({ x: loc.x + dx, y: loc.y + dy, z: loc.z + dz }));
  // A waterlogged block (a slab, a fence, a leaf) holds water under its own name.
  const around = near.map((n) => (n?.isWaterlogged ? "minecraft:water" : n?.typeId));
  const why = R.climbRefusal(id, around);
  if (why) return why;
  const spot = { ...loc, dim: b.dimension.id };
  if (!protect.loaded || !R.inWindow(protect.center, spot)) return "the protected points don't cover it";
  if (R.isProtected(spot, protectedPoints(b))) return "it is near a protected point";
  const tool = R.bestTool(String(id).replace(/^minecraft:/, ""), slots(b));
  return tool.missing && !(hand && R.byHand(id)) ? `needs a ${tool.missing}` : null;
};

/** A climb at the face ahead (or, `down`, off the canopy underfoot): its blocks, every
 * one checked before the first is dug, or null when there is no face to step onto or any
 * of them may not be dug. */
const climbStart = (b, to, tick, down = false, hand = false) => {
  const idAt = (x, y, z) => b.dimension.getBlock({ x, y, z })?.typeId;
  const plan = down ? R.descendPlan(b.location, idAt) : R.climbPlan(b.location, to, idAt);
  if (!plan) return null;
  for (const loc of plan.blocks) {
    if (!R.passable(b.dimension.getBlock(loc)?.typeId) && climbBlocked(b, loc, hand)) return null;
  }
  return { blocks: plan.blocks, start: tick, cur: null, down, flat: Boolean(plan.flat), hand, col: plan.col };
};

/** One loop of a climb: a block being dug that is now open was taken; then the first
 * block still in the way (sand or gravel may have fallen back in) is checked again and
 * dug, and the climb is "done" once none is. */
const climbStep = (b, c, tick) => {
  if (tick - c.start > R.CLIMB_TICKS) return "fail";
  if (c.cur) {
    const now = b.dimension.getBlock(c.cur)?.typeId;
    // Still the block it began on: the dig goes on, for as long as any natural block takes
    // with its tool. Past that it was dug and the same kind fell back in (gravel on
    // gravel), so it is checked and dug again. Another kind is a new block at once.
    if (now === c.curId && tick - c.since < c.redig) return null;
    if (now !== c.curId) tookBlock(b, c.cur, tick);
    c.cur = null;
  }
  const loc = c.blocks.find((l) => !R.passable(b.dimension.getBlock(l)?.typeId));
  if (!loc) return "done";
  if (climbBlocked(b, loc, c.hand)) return "fail";
  const id = b.dimension.getBlock(loc)?.typeId;
  const tool = R.bestTool(String(id).replace(/^minecraft:/, ""), slots(b));
  toHotbar(b, tool.slot ?? -1);
  c.redig = tool.missing ? R.HAND_REDIG_TICKS : R.REDIG_TICKS;
  b.lookAtBlock?.(loc);
  b.breakBlock(loc);
  c.cur = loc;
  c.curId = id;
  c.since = tick;
  return null;
};

/** A trip as hops of at most HOP_MAX blocks: each hop's height is found, and a partial or
 * stalled hop is tried again bent to each side (DETOUR_TURNS), then, with `direct`, walked
 * straight at with no pathing, then shorter. A hop that failed every heading at `tries`
 * lengths is stuck. */
const walker = (target, arrived, tries = R.HOP_TRIES, turns = R.DETOUR_TURNS, direct = true, climb = false, straight = false) => {
  // With `straight` (a long trip), each hop is first walked straight at, at a run (turn
  // -1): the game's pathing winds (the box, 2027-01-01: 60 blocks of open ground at 1.5 a
  // second, up to 20 off the line), where a straight run went 4. Pathing is the fallback.
  const firstTurn = direct && straight ? -1 : 0;
  const s = { len: R.HOP_MAX, tries: 0, turn: firstTurn, hop: null, last: false, move: null, climb: null, climbs: 0 };
  const run = (b, on) => {
    try {
      b.isSprinting = on;
    } catch {
      // A body that can't sprint (too hungry) walks.
    }
  };
  // The direct move is the heading after the last turn.
  const headings = turns.length + (direct ? 1 : 0);
  // Well under its goal and all but at its column, with climbs allowed, once every way
  // round has failed: a stair up instead (upStep), once a walk, headings nearest the goal's
  // way first, with its own time on top of the trip's.
  const upInstead = (b) => {
    const p = b.location;
    if (!climb || s.upped || target.y === undefined || target.y - R.feetY(p.y) < 2) return false;
    if (Math.hypot(target.x - p.x, target.z - p.z) >= R.UP_NEAR) return false;
    const order = [...R.HEADINGS4].sort(([ax, az], [bx, bz]) => (bx - ax) * (target.x - p.x) + (bz - az) * (target.z - p.z));
    s.extra = (target.y - R.feetY(p.y)) * R.UP_STEP_TICKS;
    Object.assign(s, { hop: null, move: null, climb: null, upped: true, up: { h: 0, order, steps: 0, climb: null, to: null, moveAt: system.currentTick } });
    return true;
  };
  const fail = (b) => {
    b.stopMoving();
    run(b, false);
    if (s.climb) b.stopBreakingBlock?.();
    s.hop = null;
    s.move = null;
    s.climb = null;
    s.climbs = 0;
    // The straight run failed: the pathed headings at the same length, no try spent.
    if (s.turn === -1) {
      s.turn = 0;
      return null;
    }
    // The hop onto the target's own column isn't bent: a detour from a block or two short
    // "arrives" at once and would start the straight try over, until the deadline.
    s.turn = s.last && s.turn < turns.length ? turns.length : s.turn + 1;
    if (s.turn < headings) return null;
    s.turn = 0;
    s.tries += 1;
    s.len = R.shorter(s.len);
    if (s.tries >= tries && upInstead(b)) return null;
    return s.tries >= tries ? "stuck" : null;
  };
  const plan = (b, pos, turn) => {
    const col = R.hopToward(pos, target, s.len, turn);
    const last = col.x === target.x && col.z === target.z;
    const y = last && target.y !== undefined ? target.y : (standAt(b.dimension, col) ?? pos.y);
    s.last = last;
    return { x: col.x, y, z: col.z };
  };
  // On a canopy every way off is a fall: dig the leaf underfoot and drop a level.
  const goDown = (b, tick) => {
    const down = climb && s.climbs < R.CLIMBS_MAX ? climbStart(b, s.hop.to, tick, true) : null;
    if (!down) return false;
    b.stopMoving();
    s.climbs += 1;
    s.climb = down;
    return true;
  };
  const startDirect = (b, pos, tick) => {
    const to = plan(b, pos, 0);
    // Over its goal on a canopy (trial 51: on the leaves 5 over its own crafting table):
    // no way sideways gets it down, and a straight move there is no move at all.
    const over = target.y !== undefined && Math.hypot(target.x - pos.x, target.z - pos.z) < 1 && pos.y - target.y > R.ARRIVE_BLOCKS;
    if (over && s.turn !== -1) {
      s.hop = R.walkStart(to, pos, tick);
      s.move = R.directStart(to, pos, tick);
      if (goDown(b, tick)) return null;
    }
    const first = R.directStep(R.directStart(to, pos, tick), { pos, tick, inWater: false, ...lookAhead(b, to) });
    // The straight run never digs its way: a drop or a face is pathed round instead.
    if (first.act === "fail" && first.why === "drop" && s.turn !== -1) {
      s.hop = R.walkStart(to, pos, tick);
      s.move = R.directStart(to, pos, tick);
      if (goDown(b, tick)) return null;
    }
    if (first.act === "fail") return fail(b);
    b.moveToLocation(to, { faceTarget: true });
    run(b, true);
    s.hop = R.walkStart(to, pos, tick);
    s.move = first.walk;
    return null;
  };
  // Under its goal (a pit it dug a tree out of, a mine's floor under home): a stair dug up
  // one way, a quarter round when that way won't dig, till level with it. Trial 64
  // (2027-01-02) stood 4 under its own crafting table and every walk there was "stuck":
  // a hop to its own column is no move, and a climb needs a face ahead.
  // No face any way (open cave all round, trial 66): a block jumped up onto, under its own
  // feet, as a player towers. Only with a plain block and open air over its head.
  const pillarStart = (b, pos, tick) => {
    const at = towerAt(b, pos);
    if (!at) return "stuck";
    b.stopMoving();
    s.up.pillar = { ...at, at: tick, jumpAt: -Infinity };
    return null;
  };
  // Wading in shallow water at a bank 2 high (trial 67's swamp pocket): a jump does nothing
  // in water and no step is dug by it, so a block goes in the water under its feet and the
  // bank is a step from there. A few a walk.
  const wadeStart = (b, pos, tick) => {
    if ((s.wades ?? 0) >= R.WADES_MAX) return false;
    const at = towerAt(b, pos);
    if (!at || !R.isWet(b.dimension.getBlock(at)?.typeId)) return false;
    b.stopMoving();
    s.wades = (s.wades ?? 0) + 1;
    s.wade = { ...at, at: tick, jumpAt: -Infinity };
    return true;
  };
  const wadeStep = (b, pos, tick) => {
    const w = s.wade;
    const idAt = (l) => b.dimension.getBlock(l)?.typeId;
    if (!R.passable(idAt(w))) {
      if (R.feetY(pos.y) >= w.y + 1 || tick - w.at > R.PILLAR_TICKS) Object.assign(s, { wade: null, hop: null, move: null });
      return null;
    }
    if (tick - w.at > R.PILLAR_TICKS) {
      s.wade = null;
      return fail(b);
    }
    if (pos.y >= w.y + R.PILLAR_RISE) {
      const slot = towerSlot(b);
      if (!slot) {
        s.wade = null;
        return fail(b);
      }
      toHotbar(b, slot.slot);
      b.useItemInSlotOnBlock(b.selectedSlotIndex, { x: w.x, y: w.y - 1, z: w.z }, Direction.Up);
    } else if (tick - w.jumpAt >= R.PILLAR_JUMP_TICKS) {
      w.jumpAt = tick;
      try {
        b.applyImpulse({ x: 0, y: R.SWIM_LIFT, z: 0 });
      } catch {
        b.jump();
      }
    }
    return null;
  };
  const pillarStep = (b, pos, tick) => {
    const u = s.up;
    const pl = u.pillar;
    const idAt = (l) => b.dimension.getBlock(l)?.typeId;
    if (!R.passable(idAt(pl))) {
      // Down, and on top of it: the stair's headings are tried again from a level up.
      if (R.feetY(pos.y) >= pl.y + 1 || tick - pl.at > R.PILLAR_TICKS) Object.assign(u, { pillar: null, h: 0, steps: u.steps + 1 });
      return null;
    }
    if (tick - pl.at > R.PILLAR_TICKS) return "stuck";
    if (pos.y >= pl.y + R.PILLAR_RISE) {
      const slot = towerSlot(b);
      if (!slot) return "stuck";
      toHotbar(b, slot.slot);
      b.useItemInSlotOnBlock(b.selectedSlotIndex, { x: pl.x, y: pl.y - 1, z: pl.z }, Direction.Up);
    } else if (tick - pl.jumpAt >= R.PILLAR_JUMP_TICKS) {
      pl.jumpAt = tick;
      b.jump();
    }
    return null;
  };
  const upStep = (b, pos, tick) => {
    const u = s.up;
    const feet = R.feetY(pos.y);
    const turn = () => {
      b.stopBreakingBlock?.();
      Object.assign(u, { h: u.h + 1, climb: null, to: null });
      return u.h >= u.order.length ? pillarStart(b, pos, tick) : null;
    };
    if (feet >= target.y - 1 || u.steps >= R.UP_STEPS) {
      s.up = null;
      Object.assign(s, { hop: null, move: null, tries: 0, turn: firstTurn, len: R.HOP_MAX, climbs: 0 });
      return null;
    }
    if (u.pillar) return pillarStep(b, pos, tick);
    if (u.climb) {
      const r = climbStep(b, u.climb, tick);
      if (r === "fail") return turn();
      if (r === "done") {
        u.to = { x: u.climb.col.x + 0.5, y: u.climb.flat ? feet : feet + 1, z: u.climb.col.z + 0.5 };
        u.climb = null;
        u.moveAt = tick;
        b.jump();
        b.moveToLocation(u.to, { faceTarget: true });
      }
      return null;
    }
    if (u.to) {
      if (Math.abs(pos.x - u.to.x) < 0.4 && Math.abs(pos.z - u.to.z) < 0.4 && Math.abs(pos.y - u.to.y) < 0.6) {
        u.to = null;
        u.steps += 1;
        return null;
      }
      if (tick - u.moveAt > R.STRIP_MOVE_TICKS) return turn();
      b.moveToLocation(u.to, { faceTarget: true });
      if (u.to.y > Math.floor(pos.y) && tick - u.moveAt > R.JUMP_STALL_TICKS / 2) b.jump();
      return null;
    }
    const [dx, dz] = u.order[u.h];
    const c = climbStart(b, { x: pos.x + dx * R.HOP_MAX, z: pos.z + dz * R.HOP_MAX }, tick, false, true);
    // No face that way (open at its feet): no step up there.
    if (!c || c.flat) return turn();
    b.stopMoving();
    u.climb = c;
    return null;
  };
  const walk = (b, tick) => {
    const pos = b.location;
    if (arrived(pos)) return "arrived";
    if (s.up) return upStep(b, pos, tick);
    if (!s.hop) {
      if (s.turn === turns.length || s.turn === -1) return startDirect(b, pos, tick);
      const to = plan(b, pos, turns[s.turn]);
      const nav = b.navigateToLocation(to);
      // B0: a partial path leaves the bot standing still, so it counts as a failed hop.
      if (!nav?.isFullPath) return fail(b);
      s.hop = R.walkStart(to, pos, tick);
      return null;
    }
    if (s.climb) {
      const r = climbStep(b, s.climb, tick);
      if (r === "fail") return fail(b);
      if (r === "done") {
        const up = !s.climb.down && !s.climb.flat;
        s.climb = null;
        if (up) b.jump();
        b.moveToLocation(s.hop.to, { faceTarget: true });
        // The digging was no stall: the hop and the move count progress from here.
        s.hop = R.walkStart(s.hop.to, pos, tick);
        s.move = R.directStart(s.hop.to, pos, tick);
      }
      return null;
    }
    if (s.wade) return wadeStep(b, pos, tick);
    if (s.move) {
      const look = lookAhead(b, s.hop.to);
      const d = R.directStep(s.move, { pos, tick, inWater: Boolean(b.isInWater), ...look });
      if (d.act === "jump" && b.isInWater && look.ahead.wall && !look.deepHere && wadeStart(b, pos, tick)) return null;
      if (d.act === "fail" && d.why === "drop" && s.turn !== -1 && goDown(b, tick)) return null;
      if (d.act === "fail") return fail(b);
      s.move = d.walk;
      if (d.act === "jump") b.jump();
      if (d.act === "climb") {
        const plan = climb && s.turn !== -1 && s.climbs < R.CLIMBS_MAX ? climbStart(b, s.hop.to, tick, false, s.tries >= tries - 1) : null;
        if (!plan) return fail(b);
        b.stopMoving();
        s.climbs += 1;
        s.climb = plan;
        return null;
      }
    }
    const { walk, outcome } = R.walkStep(s.hop, pos, tick);
    s.hop = walk;
    if (outcome === "arrived") {
      if (arrived(pos)) return "arrived";
      // At the target's own column and still short of the goal (a block out of reach
      // from there): another hop would be zero blocks long, so it is a failed try.
      if (s.last) return fail(b);
      if (s.move) b.stopMoving();
      Object.assign(s, { hop: null, move: null, tries: 0, turn: firstTurn, len: R.HOP_MAX, climbs: 0 });
      return null;
    }
    return outcome === "stuck" ? fail(b) : null;
  };
  // A stair up's own time, for the trip's deadline.
  walk.extra = () => s.extra ?? 0;
  return walk;
};

// ---- strip_mine (§B1c) -----------------------------------------------------------------

/** Why a strip mine stops before digging `loc`, or null: B1a's protected points and
 * window, the mine's own block rules, and a tool that gets the block's drop. */
const mineBlocked = (b, loc, also = null, hand = false) => {
  // A new set half sent: home, rather than dig against points about to be replaced.
  if (!protect.loaded) return "the protected points are being replaced";
  const id = b.dimension.getBlock(loc)?.typeId;
  const near = R.FACES.map(([dx, dy, dz]) => b.dimension.getBlock({ x: loc.x + dx, y: loc.y + dy, z: loc.z + dz }));
  const around = near.map((n) => (n?.isWaterlogged ? "minecraft:water" : n?.typeId));
  const why = R.mineRefusal(id, around, also);
  if (why) return why;
  const spot = { ...loc, dim: b.dimension.id };
  if (!R.inWindow(protect.center, spot)) return "the next block is past the area the protected points cover";
  if (R.isProtected(spot, protectedPoints(b))) return "the next block is near a protected point";
  const tool = R.bestTool(String(id).replace(/^minecraft:/, ""), slots(b));
  return tool.missing && !(hand && R.byHand(id)) ? `needs a ${tool.missing}` : null;
};

const stripMineTask = (q, b, tick) =>
  mineTask(b, tick, "strip_mine", (origin) => ({
    moves: R.stripPlan(origin, { dir: q.dir, down: q.down, length: q.length, branchEvery: q.branch_every, branchLen: q.branch_len }),
  }));

/** Digs to one block it was told of (an ore a look or a mine saw, §B2b): stairs and a
 * tunnel to it, as strip_mine digs and with its rules, then back up the same way. */
const mineToTask = (q, b, tick) =>
  mineTask(b, tick, "mine_to", (origin) => {
    const why = R.mineToRefusal(origin, q.to);
    if (why) return { refuse: why };
    const moves = R.mineToPlan(origin, q.to);
    return moves ? { moves } : { refuse: "no safe way to dig to that block from here" };
  });

/** A dig along planned moves from a start column by the bot, and back: strip_mine's and
 * mine_to's one body. `planOf(origin)` answers { moves } or { refuse }. */
const mineTask = (b, tick, kind, planOf) => {
  if (!protect.loaded || tick - protect.loadedAt > R.PROTECT_FRESH_TICKS) {
    return { refuse: "the protected points weren't sent for this mine" };
  }
  // The block the bot stands on, which over an edge needn't be the one under its middle:
  // the stair is planned from that column, and the bot steps to its middle first.
  const p = b.location;
  const y = R.feetY(p.y);
  const cols = [[0, 0], [-R.SWEEP_SIDE, 0], [R.SWEEP_SIDE, 0], [0, -R.SWEEP_SIDE], [0, R.SWEEP_SIDE], [-R.SWEEP_SIDE, -R.SWEEP_SIDE], [R.SWEEP_SIDE, -R.SWEEP_SIDE], [-R.SWEEP_SIDE, R.SWEEP_SIDE], [R.SWEEP_SIDE, R.SWEEP_SIDE]]
    .map(([dx, dz]) => ({ x: Math.floor(p.x + dx), y, z: Math.floor(p.z + dz) }));
  const origin = cols.find((c) => {
    const id = b.dimension.getBlock({ ...c, y: y - 1 })?.typeId;
    return !R.passable(id) && !R.isHazard(id);
  });
  if (!origin) return { refuse: "stand on solid ground to start a mine" };
  const plan = planOf(origin);
  if (plan.refuse) return plan;
  const { moves } = plan;
  const deadline = tick + R.stripTicks(moves);
  const before = counts(b);
  // i: the move being made; cur/curId/since: the block being dug; home: the way back.
  const s = { i: 0, phase: "center", cur: null, curId: null, since: tick, broken: 0, ores: new Map(), stop: null, home: null, homeBy: 0, j: 0, moveAt: tick, filled: false, redigs: 0, clear: null, clears: 0, refills: 0, backs: 0 };
  const idAt = (l) => b.dimension.getBlock(l)?.typeId;
  const noteOres = (l) => {
    for (const [dx, dy, dz] of R.FACES) {
      const o = { x: l.x + dx, y: l.y + dy, z: l.z + dz };
      const id = idAt(o);
      if (R.isOre(id) && s.ores.size < R.ORES_REPORTED) s.ores.set(`${o.x},${o.y},${o.z}`, { block: String(id).replace(/^minecraft:/, ""), at: o });
    }
  };
  const result = (b, status, outcome) => {
    const after = counts(b);
    const picked = {};
    for (const [k, n] of after) {
      const got = n - (before.get(k) ?? 0);
      if (got > 0 && Object.keys(picked).length < 8) picked[k.replace(/^minecraft:/, "")] = got;
    }
    // The block is gone once its spot is open, even if the step into it was cut short.
    const last = moves.at(-1)?.to;
    const reached = kind === "mine_to" ? { reached: s.i >= moves.length || (last && R.passable(idAt(last))) } : {};
    // Ended on its own: back at the start, or stuck where a retrace is stuck again.
    wayOut = undefined;
    return [status, { outcome, broken: s.broken, ores: [...s.ores.values()], picked, at: at(b), ...reached }];
  };
  const homePath = () => {
    const home = R.stripHome(origin, moves, s.i);
    // Cut off mid-step, the bot may already be down in the next spot: back to the last
    // one it stood on first, or the way home starts two corners up.
    if (s.phase === "step") home.unshift(s.i > 0 ? moves[s.i - 1].to : origin);
    return home;
  };
  const goHome = (b, tick, why) => {
    s.stop = why;
    s.home = homePath();
    s.homeBy = tick + R.homeTicks(s.home.length + 1);
    s.j = 0;
    s.phase = "home";
    s.moveAt = tick;
    if (s.cur) b.stopBreakingBlock?.();
    s.cur = null;
  };
  // A step to stand at `to`: walked at straight, jumped up when it is higher.
  const stepTo = (b, to, tick) => {
    const p = b.location;
    const there = Math.abs(p.x - (to.x + 0.5)) < 0.4 && Math.abs(p.z - (to.z + 0.5)) < 0.4 && Math.abs(p.y - to.y) < 0.6;
    if (there) return "there";
    if (tick - s.moveAt > R.STRIP_MOVE_TICKS) return "stuck";
    b.moveToLocation({ x: to.x + 0.5, y: to.y, z: to.z + 0.5 }, { faceTarget: true });
    if (to.y > Math.floor(p.y) && tick - s.moveAt > R.JUMP_STALL_TICKS / 2) b.jump();
    return null;
  };
  const steps = {
    center(b, tick) {
      const r = stepTo(b, origin, tick);
      if (r === "stuck") return result(b, "failed", "couldn't stand in the middle of the start");
      if (r === "there") Object.assign(s, { phase: "dig", moveAt: tick });
      return null;
    },
    dig(b, tick) {
      const m = moves[s.i];
      if (!m) {
        goHome(b, tick, "finished");
        return null;
      }
      if (s.cur) {
        const now = idAt(s.cur);
        // Gravel refills a dug block with its own kind: after REDIG_TICKS it is dug again,
        // as a climb does, a few times a move at most.
        const refill = now === s.curId && R.falls(now) && tick - s.since >= R.REDIG_TICKS;
        if (now === s.curId && !refill && tick - s.since < R.BREAK_MAX_TICKS) return null;
        if (now === s.curId && (!refill || s.redigs >= R.REDIGS_MAX)) {
          goHome(b, tick, refill ? "gravel kept falling in" : "a block wouldn't break");
          return null;
        }
        if (refill) s.redigs += 1;
        s.broken += 1;
        tookBlock(b, s.cur, tick);
        s.cur = null;
      }
      if (inventory(b)?.emptySlotsCount === 0) {
        goHome(b, tick, "inventory full");
        return null;
      }
      const next = m.dig.find((l) => !R.passable(idAt(l)));
      if (next) {
        // Over the bot's own head (a stair up's head room), sand or gravel on top would
        // fall onto it once this block is gone.
        const here = s.i > 0 ? moves[s.i - 1].to : origin;
        if (next.x === here.x && next.z === here.z && next.y > here.y && R.falls(idAt({ ...next, y: next.y + 1 }))) {
          goHome(b, tick, "sand or gravel is over the head room");
          return null;
        }
        const why = mineBlocked(b, next);
        if (why) {
          goHome(b, tick, why);
          return null;
        }
        const id = idAt(next);
        if (R.isOre(id) && s.ores.size < R.ORES_REPORTED) s.ores.set(`${next.x},${next.y},${next.z}`, { block: String(id).replace(/^minecraft:/, ""), at: next });
        toHotbar(b, R.bestTool(String(id).replace(/^minecraft:/, ""), slots(b)).slot ?? -1);
        b.lookAtBlock?.(next);
        b.breakBlock(next);
        Object.assign(s, { cur: next, curId: id, since: tick });
        return null;
      }
      // Cleared: never step onto open air, a fluid or a hazard under the spot. A one-block
      // gap (the ground sloping away at the start) is filled once with a plain block.
      const under = { x: m.to.x, y: m.to.y - 1, z: m.to.z };
      const floor = idAt(under);
      if (R.passable(floor) || R.isHazard(floor)) {
        const fill = slots(b).find((it) => R.FILL.has(it.typeId.replace(/^minecraft:/, "")));
        const spot = { ...under, dim: b.dimension.id };
        const mayFill = R.inWindow(protect.center, spot) && !R.isProtected(spot, protectedPoints(b));
        if (!s.filled && fill && mayFill && R.fillable(floor, idAt({ ...under, y: under.y - 1 }))) {
          s.filled = true;
          toHotbar(b, fill.slot);
          b.useItemInSlotOnBlock(b.selectedSlotIndex, { ...under, y: under.y - 1 }, Direction.Up);
          return null;
        }
        goHome(b, tick, "a cave or a drop is under the next spot");
        return null;
      }
      Object.assign(s, { phase: "step", moveAt: tick, filled: false, redigs: 0 });
      return null;
    },
    step(b, tick) {
      const to = moves[s.i].to;
      const r = stepTo(b, to, tick);
      if (r === "stuck") {
        // Gravel from above fell into the spot once it was dug: dug again, a few times a
        // spot. Trial 63 (2027-01-02) found it refilled, turned home, and stuck there.
        const refilled = [to, { ...to, y: to.y + 1 }].some((l) => R.falls(idAt(l)));
        if (refilled && s.refills < R.REDIGS_MAX) {
          s.refills += 1;
          Object.assign(s, { phase: "dig", moveAt: tick });
          return null;
        }
        goHome(b, tick, "couldn't step into the dug spot");
        return null;
      }
      if (r === "there") {
        noteOres(to);
        noteOres({ ...to, y: to.y + 1 });
        b.stopMoving();
        s.i += 1;
        s.refills = 0;
        s.phase = "dig";
      }
      return null;
    },
    home(b, tick) {
      const to = s.home[s.j];
      if (!to) {
        b.stopMoving();
        return result(b, "done", s.stop);
      }
      if (s.clear) {
        // A block in its own way back being broken: on once it's gone, or the way is stuck.
        const gone = R.passable(idAt(s.clear));
        if (!gone && tick - s.since < R.BREAK_MAX_TICKS) return null;
        if (!gone) {
          b.stopBreakingBlock?.();
          return result(b, "failed", `stuck on the way back (${s.stop})`);
        }
        s.broken += 1;
        tookBlock(b, s.clear, tick);
        s.clear = null;
        s.moveAt = tick;
        return null;
      }
      const r = stepTo(b, to, tick);
      if (r === "stuck") {
        // Gravel or sand fallen into its stair, or a block in the way: dug out with what it
        // holds, hand or tool, a few times a trip. Trial 26 (2026-12-31) wore out its last
        // pickaxe down a mine, found its stair filled, and stopped stuck at y 37.
        // A step up needs room for the jump over where it stands too: trial 62 (2027-01-02)
        // walked down a mine_to's stair past a block at head height, which a step down
        // never needs, and stuck 10 blocks under its home on the way back.
        const p = b.location;
        const here = { x: Math.floor(p.x), y: R.feetY(p.y), z: Math.floor(p.z) };
        // Not under sand or gravel, which would fall down its own column onto it.
        const jump = to.y > here.y && !R.falls(idAt({ ...here, y: here.y + 3 })) ? [{ ...here, y: here.y + 2 }] : [];
        const block = [to, { ...to, y: to.y + 1 }, ...jump].find((l) => !R.passable(idAt(l)));
        if (block && s.clears < R.REDIGS_MAX && !R.isHazard(idAt(block)) && !mineBlocked(b, block)) {
          s.clears += 1;
          // The way home's allowance is for walking: a dig gets its own time on top.
          s.homeBy += R.STRIP_MOVE_TICKS + R.BREAK_MAX_TICKS;
          b.stopMoving();
          toHotbar(b, R.bestTool(String(idAt(block)).replace(/^minecraft:/, ""), slots(b)).slot ?? -1);
          b.lookAtBlock?.(block);
          b.breakBlock(block);
          Object.assign(s, { clear: block, since: tick });
          return null;
        }
        // Nothing in the way, and still no step up: back off the step it stands on and on
        // again, for a fresh run at it (trial 63: stuck on a clear stair a walk then climbed).
        if (!block && s.backs < R.WAY_BACKS) {
          s.backs += 1;
          s.j = Math.max(0, s.j - 2);
          s.moveAt = tick;
          s.homeBy += 2 * R.STRIP_MOVE_TICKS;
          return null;
        }
        return result(b, "failed", `stuck on the way back (${s.stop})`);
      }
      if (r === "there") {
        s.j += 1;
        s.moveAt = tick;
      }
      return null;
    },
  };
  return {
    kind,
    step(b, tick) {
      // Out of time digging: still walk home, on the way home's own allowance.
      if (s.phase === "home" && tick >= s.homeBy) {
        if (s.clear) b.stopBreakingBlock?.();
        return result(b, "failed", `out of time on the way back (${s.stop})`);
      }
      if (s.phase !== "home" && tick >= deadline) {
        goHome(b, tick, "out of time");
        return null;
      }
      return steps[s.phase](b, tick);
    },
    cancel(b) {
      b.stopBreakingBlock?.();
      b.stopMoving();
    },
    // Cut short underground (a reflex, a stop): its way out is kept for leave_mine, as a
    // walk can't climb the stair (the box, 2026-12-30: stuck three times at y 46).
    cut(b) {
      const spots = s.phase === "home" ? s.home.slice(s.j) : s.phase === "center" ? [] : homePath();
      wayOut = spots.length ? { spots, dim: b.dimension.id } : undefined;
      return { broken: s.broken, ...(wayOut ? { way_out: true } : {}) };
    },
  };
};

/** leave_mine: walks a cut-short mine's way out, from the spot on it nearest the bot. */
const leaveMineTask = (b, tick) => {
  const way = wayOut;
  if (!way || way.dim !== b.dimension.id) return { fail: "no mine to leave: none was cut short" };
  const spots = way.spots.slice(R.wayOutFrom(way.spots, b.location));
  const deadline = tick + R.homeTicks(spots.length + 1);
  let j = 0;
  let moveAt = tick;
  return {
    kind: "leave_mine",
    step(b, tick) {
      const to = spots[j];
      if (!to) {
        b.stopMoving();
        wayOut = undefined;
        return ["done", { outcome: "out", at: at(b) }];
      }
      if (tick >= deadline) return ["failed", { outcome: "out of time on the way out", at: at(b) }];
      const p = b.location;
      if (Math.abs(p.x - (to.x + 0.5)) < 0.4 && Math.abs(p.z - (to.z + 0.5)) < 0.4 && Math.abs(p.y - to.y) < 0.6) {
        j += 1;
        moveAt = tick;
        return null;
      }
      if (tick - moveAt > R.STRIP_MOVE_TICKS) return ["failed", { outcome: "stuck on the way out", at: at(b) }];
      b.moveToLocation({ x: to.x + 0.5, y: to.y, z: to.z + 0.5 }, { faceTarget: true });
      if (to.y > Math.floor(p.y) && tick - moveAt > R.JUMP_STALL_TICKS / 2) b.jump();
      return null;
    },
    cancel(b) {
      b.stopMoving();
    },
  };
};

/** recover: back to where it died for its own drops (only the item entities read at
 * respawn), by the dig's way in when it died in one, as a walk can't take a stair. It
 * never digs. Ended in a mine, the way out is kept for leave_mine. */
const recoverTask = (b, tick) => {
  const d = drops;
  if (!d || d.dim !== b.dimension.id) return { fail: "nothing of its own to pick up" };
  // The way out runs from the deep end to the mine's start: walked the other way in.
  const way = d.way?.length ? [...d.way].reverse() : [];
  const entry = way[0] ? { x: way[0].x + 0.5, y: way[0].y, z: way[0].z + 0.5 } : d.at;
  const deadline = tick + R.goToTicks(b.location, entry) + R.homeTicks(way.length) + R.RECOVER_PICK_TICKS * 2;
  const walk = walker(entry, (p) => R.dist(p, entry) <= (way.length ? 1 : R.DEATH_DROP_REACH), R.HOP_TRIES, R.DETOUR_TURNS, true, false);
  const s = { phase: "walk", j: 0, moveAt: tick, pickAt: tick, seen: Infinity, entered: false };
  const owned = (b) => itemsNear(b, d.at, R.DEATH_DROP_REACH + 2).filter(([e]) => d.ids.has(e.id));
  const end = (b, status, outcome) => {
    b.stopMoving();
    const left = owned(b).length;
    // Its things picked up or gone: nothing to come back for.
    if (status === "done") drops = undefined;
    if (s.entered && d.way?.length) wayOut = { spots: d.way, dim: d.dim };
    return [status, { outcome, recovered: d.ids.size - left, lying: left, at: at(b), ...(wayOut ? { way_out: true } : {}) }];
  };
  const steps = {
    walk(b, tick) {
      const r = walk(b, tick);
      if (r === "stuck") return end(b, "failed", "stuck on the way back to its things");
      if (r === "arrived") Object.assign(s, { phase: way.length ? "in" : "pick", moveAt: tick, pickAt: tick });
      return null;
    },
    in(b, tick) {
      const to = way[s.j];
      if (!to) {
        Object.assign(s, { phase: "pick", pickAt: tick });
        return null;
      }
      s.entered = true;
      const p = b.location;
      if (Math.abs(p.x - (to.x + 0.5)) < 0.4 && Math.abs(p.z - (to.z + 0.5)) < 0.4 && Math.abs(p.y - to.y) < 0.6) {
        s.j += 1;
        s.moveAt = tick;
        return null;
      }
      if (tick - s.moveAt > R.STRIP_MOVE_TICKS) return end(b, "failed", "stuck on the way into the mine");
      b.moveToLocation({ x: to.x + 0.5, y: to.y, z: to.z + 0.5 }, { faceTarget: true });
      if (to.y > Math.floor(p.y) && tick - s.moveAt > R.JUMP_STALL_TICKS / 2) b.jump();
      return null;
    },
    pick(b, tick) {
      const here = owned(b);
      if (!here.length) return end(b, "done", "picked up");
      if (here.length < s.seen) s.pickAt = tick;
      s.seen = here.length;
      if (tick - s.pickAt > R.RECOVER_PICK_TICKS) return end(b, "done", "some out of reach");
      const [[nearest]] = here.sort(([a], [c]) => R.dist(b.location, a.location) - R.dist(b.location, c.location));
      b.navigateToLocation(nearest.location);
      return null;
    },
  };
  return {
    kind: "recover",
    step(b, tick) {
      if (tick >= deadline) return end(b, "failed", "out of time");
      return steps[s.phase](b, tick);
    },
    cancel(b) {
      b.stopMoving();
    },
    // Cut short (a reflex): its things are still there, and a way out if it went in.
    cut(b) {
      if (s.entered && d.way?.length) wayOut = { spots: d.way, dim: d.dim };
      return wayOut ? { way_out: true } : {};
    },
  };
};

/** hole_up: the night in a hole (§B2b, bot_rules holePlan): digs the shaft, drops in,
 * covers it, waits for the sun, and climbs out by a stair to one side. Sent again while
 * in its hole (a reflex cut in), it carries on from where it is. */
const holeUpTask = (b, tick) => {
  // Begun by day, a rest out of a shooter's arrows (routine SHOT_HOLES): a night's hole is
  // begun at dusk. Sent again from inside, it is the same rest as long as the sun is up.
  const until = R.holeDaylight(world.getTimeOfDay()) ? R.REST_HOLE_HEALTH : 0;
  // Every answer says whether the bot is down a hole: the routine sends this until not.
  const no = (k, why) => ({ [k]: why, extra: { hole: Boolean(hole) } });
  if (!protect.loaded || tick - protect.loadedAt > R.PROTECT_FRESH_TICKS) {
    return no("refuse", "the protected points weren't sent for this hole");
  }
  const idAt = (l) => b.dimension.getBlock(l)?.typeId;
  const p = b.location;
  const feet = { x: Math.floor(p.x), y: R.feetY(p.y), z: Math.floor(p.z) };
  const same = (a, c) => a.x === c.x && a.y === c.y && a.z === c.z;
  let plan;
  let phase;
  let j = 0;
  // Anywhere down its shaft (a cut mid-dig), at its bottom, or on its stair out.
  const inShaft = (pl) => feet.x === pl.bottom.x && feet.z === pl.bottom.z && feet.y > pl.bottom.y && feet.y <= pl.cover.y + 1;
  if (hole && hole.dim === b.dimension.id && (inShaft(hole.plan) || [hole.plan.bottom, ...hole.plan.out.steps].some((s) => same(s, feet)))) {
    plan = hole.plan;
    if (inShaft(plan)) phase = "dig";
    else if (!same(plan.bottom, feet)) {
      phase = "out";
      j = plan.out.steps.findIndex((s) => same(s, feet)) + 1;
    } else phase = R.passable(idAt(plan.cover)) ? "cover" : "wait";
  } else {
    // Out of the last hole some other way (a walk, a flee): its record is no use.
    hole = undefined;
    // A hillside's stair dug out only with no wall of its own about: near the bed its far
    // steps are the wall's ring, and a gap there lets the night in.
    plan = R.holePlan(p, idAt, { slope: !wallRecord() });
    if (plan.refuse) return no("refuse", plan.refuse);
    // The shaft's own dirt or stone, once dug, is a cover too: stone only with a pickaxe,
    // as by hand it drops nothing.
    const plain = (id) => R.FILL.has(String(id).replace(/^minecraft:/, "")) || /grass_block$/.test(String(id));
    const drops = (id) => !R.bestTool(String(id).replace(/^minecraft:/, ""), slots(b)).missing;
    if (!slots(b).some((it) => plain(it.typeId)) && !plan.shaft.some((l) => plain(idAt(l)) && drops(idAt(l)))) {
      return no("fail", "needs a plain block (cobblestone, dirt) to cover the hole with");
    }
    for (const l of [...plan.clear, ...plan.shaft, ...plan.out.dig]) {
      // Stone soft enough by hand too: trial 59 (2027-01-01, a new world) had no pickaxe
      // on a stony hill at dusk, and all eight spots were refused for want of one.
      const why = R.passable(idAt(l)) ? null : mineBlocked(b, l, R.HOLE_SOFT, true);
      if (why) return no("refuse", why);
    }
    phase = "dig";
    // Kept from the first block dug: a cut mid-dig leaves the bot in a pit only this plan
    // gets it out of, as a new one from down there finds no side open.
    hole = { plan, dim: b.dimension.id };
  }
  // Still on the ground over the shaft's top when the dig ends: not down a hole, so the
  // routine goes back to the bed rather than send this again to fail the same way.
  const unstarted = (b) => {
    if (s.phase !== "dig" && s.phase !== "sink") return;
    if (R.feetY(b.location.y) > plan.cover.y) hole = undefined;
  };
  const deadline = tick + R.HOLE_MAX_TICKS + R.homeTicks(8);
  const s = { phase, tried: false, waitUntil: tick + (until ? R.REST_HOLE_TICKS : R.HOLE_MAX_TICKS) };
  let cur = null;
  let since = tick;
  let moveAt = tick;
  let redigs = 0;
  // Digs the next solid block of `list`: true once they're all open, a why if one won't go.
  const dig = (b, list, tick) => {
    if (cur) {
      if (!R.passable(idAt(cur))) {
        // Sand fallen back in where it was just broken: broken again, as a mine does.
        if (R.falls(idAt(cur)) && tick - since >= R.REDIG_TICKS && redigs < R.REDIGS_MAX) {
          redigs += 1;
          b.breakBlock(cur);
          since = tick;
          return false;
        }
        if (tick - since < R.BREAK_MAX_TICKS) return false;
        return "a block wouldn't break";
      }
      tookBlock(b, cur, tick);
      cur = null;
    }
    const next = list.find((l) => !R.passable(idAt(l)));
    if (!next) return true;
    // Its own cover is any plain block, cobblestone too, which a mine wouldn't dig.
    const why = same(next, plan.cover) ? null : mineBlocked(b, next, R.HOLE_SOFT, true);
    if (why) return why;
    toHotbar(b, R.bestTool(String(idAt(next)).replace(/^minecraft:/, ""), slots(b)).slot ?? -1);
    b.lookAtBlock?.(next);
    b.breakBlock(next);
    cur = next;
    since = tick;
    return false;
  };
  const stepTo = (b, to, tick) => {
    const q = b.location;
    if (Math.abs(q.x - (to.x + 0.5)) < 0.4 && Math.abs(q.z - (to.z + 0.5)) < 0.4 && Math.abs(q.y - to.y) < 0.6) return "there";
    if (tick - moveAt > R.STRIP_MOVE_TICKS) return "stuck";
    b.moveToLocation({ x: to.x + 0.5, y: to.y, z: to.z + 0.5 }, { faceTarget: true });
    if (to.y > Math.floor(q.y) && tick - moveAt > R.JUMP_STALL_TICKS / 2) b.jump();
    return null;
  };
  const steps = {
    dig(b, tick) {
      // The stair's air on a slope first, from the ground, in reach.
      const r = dig(b, [...(plan.clear ?? []), ...plan.shaft], tick);
      if (typeof r === "string") return ["failed", { why: r }];
      if (r) {
        s.phase = "sink";
        moveAt = tick;
      }
      return null;
    },
    sink(b, tick) {
      const r = stepTo(b, plan.bottom, tick);
      if (r === "stuck") return ["failed", { why: "couldn't get down the hole" }];
      if (r === "there") s.phase = "cover";
      return null;
    },
    cover(b, tick) {
      if (!R.passable(idAt(plan.cover))) {
        s.phase = "wait";
        return null;
      }
      if (tick - since > R.HOLE_COVER_TICKS && s.tried) return ["failed", { why: "couldn't cover the hole" }];
      if (s.tried) return null;
      const fill = slots(b).find((it) => R.FILL.has(it.typeId.replace(/^minecraft:/, "")));
      if (!fill) return ["failed", { why: "no plain block to cover the hole with" }];
      toHotbar(b, fill.slot);
      b.useItemInSlotOnBlock(b.selectedSlotIndex, plan.coverOn.at, Direction[plan.coverOn.face]);
      s.tried = true;
      since = tick;
      return null;
    },
    wait(b, tick) {
      const day = R.holeDaylight(world.getTimeOfDay());
      // A rest that runs into the dark waits out the night as a night's hole would, and
      // answers as one: the routine's next day starts from it.
      // On the hole's record, which a resend from inside keeps.
      if (!day && hole) hole.dark = true;
      const healed = !until || healthOf(b) >= until;
      if ((healed && day) || (tick >= s.waitUntil && (day || !until))) Object.assign(s, { phase: "open" });
      return null;
    },
    open(b, tick) {
      const r = dig(b, plan.out.dig, tick);
      if (typeof r === "string") return ["failed", { why: `couldn't dig the way out: ${r}` }];
      if (r) {
        s.phase = "out";
        moveAt = tick;
      }
      return null;
    },
    out(b, tick) {
      const to = plan.out.steps[j];
      if (!to) {
        b.stopMoving();
        const dark = Boolean(hole?.dark);
        hole = undefined;
        return ["done", { outcome: until && !dark ? "rested" : "out", at: at(b) }];
      }
      const r = stepTo(b, to, tick);
      if (r === "stuck") return ["failed", { why: "stuck climbing out of the hole" }];
      if (r === "there") {
        j += 1;
        moveAt = tick;
      }
      return null;
    },
  };
  return {
    kind: "hole_up",
    step(b, tick) {
      const out = tick >= deadline ? ["failed", { why: "out of time in the hole" }] : steps[s.phase](b, tick);
      if (out) {
        unstarted(b);
        out[1] = { ...out[1], hole: Boolean(hole) };
      }
      return out;
    },
    cancel(b) {
      b.stopBreakingBlock?.();
      b.stopMoving();
    },
    cut(b) {
      unstarted(b);
      return { hole: Boolean(hole) };
    },
  };
};

// ---- the home's wall (§B2b, bot_rules wallPlan) ---------------------------------------

// Where the wall it built stands, and its gate: { bed, dim, gate: [loc, loc], gateIn,
// gateOut, mine }. `mine`: the gate spots ("x,y,z") the bot filled itself, each written
// as it goes in; only those are ever dug, a player's filling never. Any there: shut.
const BOT_WALL = "jb:bot:wall";

const wallRecord = () => {
  try {
    const w = JSON.parse(String(world.getDynamicProperty(BOT_WALL) ?? "null"));
    const spot = (l) => l && [l.x, l.y, l.z].every(Number.isInteger);
    return w && Array.isArray(w.bed) && Array.isArray(w.gate) && w.gate.every(spot) && spot(w.gateIn) && spot(w.gateOut) ? w : undefined;
  } catch {
    return undefined;
  }
};

// Cobblestone first: the rest of FILL is natural ground, which a climb or a collect may dig.
const plainSlot = (b) =>
  slots(b).find((it) => it.typeId === "minecraft:cobblestone") ?? slots(b).find((it) => R.FILL.has(it.typeId.replace(/^minecraft:/, "")));

// A plain block to tower on, with R.TOWER_KEEP kept back for the kit (a stone pickaxe's
// cobblestone, a hole's cover).
const towerSlot = (b) => {
  const slot = plainSlot(b);
  if (!slot) return undefined;
  const kind = slot.typeId;
  const have = slots(b).reduce((n, it) => n + (it.typeId === kind ? it.amount : 0), 0);
  return have > R.TOWER_KEEP ? slot : undefined;
};

/** The block at the bot's feet a block may be placed in, to stand on (a tower's step): a
 * plain block to spare, the points loaded and it not protected, open to place in and no
 * hazard, open air over its head, and solid under it. Else undefined. */
const towerAt = (b, pos) => {
  const at = { x: Math.floor(pos.x), y: R.feetY(pos.y), z: Math.floor(pos.z) };
  const idAt = (l) => b.dimension.getBlock(l)?.typeId;
  const spot = { ...at, dim: b.dimension.id };
  const mayPlace = protect.loaded && R.inWindow(protect.center, spot) && !R.isProtected(spot, protectedPoints(b));
  if (!towerSlot(b) || !mayPlace || !R.passable(idAt(at)) || R.isHazard(idAt(at))) return undefined;
  if (!R.passable(idAt({ ...at, y: at.y + 2 })) || R.passable(idAt({ ...at, y: at.y - 1 }))) return undefined;
  return at;
};

/** The wall record for the bed `bed` in the bot's dimension, or undefined. */
const wallOf = (b, bed) => {
  const rec = wallRecord();
  return rec && bed && rec.dim === b.dimension.id && rec.bed.join() === bed.join() ? rec : undefined;
};

const spotKey = (l) => `${l.x},${l.y},${l.z}`;
const shutBy = (rec) => Array.isArray(rec?.mine) && rec.mine.length > 0;

/** A wall it shut around an older bed near this one (a bed moved or put back): its gate
 * is still to open, or the bot stays shut in behind it. */
const shutNear = (b, bed) => {
  const rec = wallRecord();
  if (!shutBy(rec) || !bed || rec.dim !== b.dimension.id) return undefined;
  return Math.max(Math.abs(rec.bed[0] - bed[0]), Math.abs(rec.bed[2] - bed[2])) <= R.WALL_RADIUS * 4 ? rec : undefined;
};

/** "shut" or "open", for the observation: the gate as the bot left it. */
const gateState = (b, bed) => {
  const rec = wallOf(b, bed) ?? shutNear(b, bed);
  if (!rec) return undefined;
  return shutBy(rec) ? "shut" : "open";
};
const plainCount = (b) => slots(b).filter((it) => R.FILL.has(it.typeId.replace(/^minecraft:/, ""))).reduce((n, it) => n + it.amount, 0);

/** home_wall: builds the ring around the bed (no `gate`), or opens or closes its gate.
 * Placing walks the inside of the ring, a block at a time from the stand wallPlan gave
 * it; a block that won't go fails the build, which a later send carries on from, as the
 * placed ones are wall by then. */
const homeWallTask = (q, b, tick) => {
  if (!protect.loaded || tick - protect.loadedAt > R.PROTECT_FRESH_TICKS) {
    return { refuse: "the protected points weren't sent for this wall" };
  }
  const home = R.homeOf(placedSpots(b), b.dimension.id);
  if (!home) return { fail: "no bed of its own to wall in" };
  const idAt = (l) => b.dimension.getBlock(l)?.typeId;
  const bed = home.bed;
  let rec = wallOf(b, bed);
  if (!rec && q.gate === "open") rec = shutNear(b, bed);
  // The wall's own bed, for a gate shut round an older one.
  const base = rec?.bed ?? bed;
  if (R.dist(b.location, { x: base[0] + 0.5, y: base[1], z: base[2] + 0.5 }) > R.WALL_RADIUS + 4) {
    return { fail: "too far from its bed to work on the wall" };
  }
  const save = (w) => {
    rec = w;
    world.setDynamicProperty(BOT_WALL, JSON.stringify(w));
  };
  const same = (a, c) => a.x === c.x && a.y === c.y && a.z === c.z;
  let todo;
  let gateOpen = false;
  let from;
  if (q.gate) {
    if (!rec) return { fail: "no wall of its own around this bed" };
    // What it filled and is still filled: a spot dug or blown open since is no longer its.
    const mine = (rec.mine ?? []).filter((k) => {
      const [x, y, z] = k.split(",").map(Number);
      return !R.passable(idAt({ x, y, z }));
    });
    // Water run in is no one's block: passable, as the record's own test.
    const theirs = rec.gate.filter((l) => !R.passable(idAt(l)) && !mine.includes(spotKey(l)));
    if (mine.length !== (rec.mine ?? []).length) save({ ...rec, mine });
    if (theirs.length) return { fail: "something it didn't put there fills the gate" };
    if (q.gate === "open") {
      gateOpen = true;
      // Only the spots it filled, and still plain blocks. No protected point check: they
      // are the bot's own, each on the record as it went in, and a player's bed set near
      // overnight would otherwise keep it shut in.
      todo = rec.gate.filter((l) => mine.includes(spotKey(l)) && R.FILL.has(String(idAt(l)).replace(/^minecraft:/, "")));
      if (todo.length < mine.length) return { fail: "something it didn't put there fills the gate" };
      if (!todo.length) return { fail: "nothing to open: the gate is open" };
      // From whichever side the bot is on, of the wall's own bed.
      const inside = Math.max(Math.abs(b.location.x - base[0] - 0.5), Math.abs(b.location.z - base[2] - 0.5)) < R.WALL_RADIUS;
      from = inside ? rec.gateIn : rec.gateOut;
    } else {
      todo = rec.gate.filter((l) => R.isOpen(idAt(l)));
      if (!todo.length) return { fail: "nothing to close: the gate is shut" };
      from = rec.gateIn;
    }
    todo = todo.map((at) => ({ at, from }));
  } else {
    // A wall it built keeps its gate, shut or not.
    const plan = R.wallPlan(bed, idAt, rec?.gate);
    if (plan.refuse) return { refuse: plan.refuse, extra: plan.lasting ? { lasting: true } : {} };
    todo = plan.fill;
    const have = plainCount(b);
    if (todo.length && have < todo.length) return { fail: `needs ${todo.length} cobblestone or other plain blocks (has ${have})`, extra: { need: todo.length, have } };
    // Its record before the first block: a cut build is still its wall to carry on.
    save({ bed, dim: b.dimension.id, gate: plan.gate, gateIn: plan.gateIn, gateOut: plan.gateOut, mine: rec?.mine ?? [] });
    if (!todo.length) return { fail: "nothing to build: the wall stands", extra: { walled: true } };
  }
  if (!gateOpen) {
    const have = plainCount(b);
    if (have < todo.length) return { fail: `needs ${todo.length} cobblestone or other plain blocks (has ${have})`, extra: { need: todo.length, have } };
    for (const { at } of todo) {
      const why = placeCheck(b, at);
      // The wall's own lower block isn't down yet, so "nothing solid under" waits for it.
      if (why?.refuse) return { refuse: why.refuse };
    }
  }
  let i = 0;
  let phase = "walk";
  let moveAt = tick;
  let since = tick;
  let tried = false;
  // A block that won't go in gets one more try from the stand spot's center: trial 13's bot,
  // stopped at its spot's edge by the chest, couldn't place the one beyond it.
  let recentered = false;
  const deadline = tick + todo.length * R.WALL_BLOCK_TICKS + R.homeTicks(8);
  const fields = (extra = {}) => ({ blocks: i, of: todo.length, ...extra });
  return {
    kind: "home_wall",
    step(b, tick) {
      if (tick >= deadline) return ["failed", { why: "out of time on the wall", ...fields() }];
      const job = todo[i];
      if (!job) {
        b.stopMoving();
        if (q.gate) return ["done", { gate: q.gate, ...fields() }];
        return ["done", { walled: true, ...fields() }];
      }
      if (phase === "walk") {
        const p = b.location;
        const to = job.from;
        const near = Math.hypot(p.x - (to.x + 0.5), p.z - (to.z + 0.5)) < (recentered ? 0.2 : 0.5) && Math.abs(p.y - to.y) < 1;
        // Recentering only ever gets as close as it can, then tries again from there.
        if (near || (recentered && tick - moveAt > R.STRIP_MOVE_TICKS)) {
          b.stopMoving();
          phase = "work";
          tried = false;
          since = tick;
          return null;
        }
        if (tick - moveAt > R.STRIP_MOVE_TICKS * 2) return ["failed", { why: "couldn't get to where it builds from", at: to, ...fields() }];
        b.moveToLocation({ x: to.x + 0.5, y: to.y, z: to.z + 0.5 }, { faceTarget: false });
        return null;
      }
      const id = idAt(job.at);
      const done = gateOpen ? R.passable(id) : !R.isOpen(id);
      if (done) {
        // The record follows each gate block as it goes in or comes out.
        // A spot filled before its own try (a player, while it walked there) isn't its.
        if (q.gate) {
          const k = spotKey(job.at);
          const rest = (rec.mine ?? []).filter((m) => m !== k);
          save({ ...rec, mine: gateOpen || !tried ? rest : [...rest, k] });
        }
        if (gateOpen) tookBlock(b, job.at, tick);
        i += 1;
        const next = todo[i];
        phase = next && !same(next.from, job.from) ? "walk" : "work";
        moveAt = tick;
        tried = false;
        recentered = false;
        return null;
      }
      if (tried) {
        if (tick - since < (gateOpen ? R.BREAK_MAX_TICKS : R.WALL_BLOCK_TICKS / 2)) return null;
        // A gate block that won't break is no footing problem: no walk for it.
        if (!recentered && !gateOpen) {
          recentered = true;
          phase = "walk";
          moveAt = tick;
          tried = false;
          return null;
        }
        return ["failed", { why: gateOpen ? "a gate block wouldn't break" : "the game didn't place a wall block", at: job.at, ...fields() }];
      }
      b.lookAtBlock?.(job.at);
      if (gateOpen) {
        toHotbar(b, R.bestTool(String(id).replace(/^minecraft:/, ""), slots(b)).slot ?? -1);
        b.breakBlock(job.at);
      } else {
        const why = placeCheck(b, job.at);
        if (why) return ["failed", { why: why.refuse ?? why.fail, at: job.at, ...fields() }];
        const fill = plainSlot(b);
        if (!fill) return ["failed", { why: "ran out of plain blocks", ...fields() }];
        toHotbar(b, fill.slot);
        const below = { x: job.at.x, y: job.at.y - 1, z: job.at.z };
        b.useItemInSlotOnBlock(b.selectedSlotIndex, below, Direction.Up);
      }
      tried = true;
      since = tick;
      return null;
    },
    cancel(b) {
      b.stopBreakingBlock?.();
      b.stopMoving();
    },
  };
};

/** A walk to `to` that crosses the bot's own open wall goes by its gate's spots first, as
 * a go_to does; `last(far)` makes the walk from there, `far` when it came round the wall
 * (no longer a few steps, so a detour is fine). */
const throughGate = (b, to, last) => {
  const rec = wallRecord();
  const legs = rec && rec.dim === b.dimension.id && !shutBy(rec) ? R.gateLegs(rec, b.location, to) : [];
  if (!legs.length) return last(false);
  const leg = (p) => walker(p, (pos) => Math.hypot(pos.x - p.x, pos.z - p.z) < (p.y === undefined ? R.ARRIVE_BLOCKS : 0.7), R.HOP_TRIES, R.DETOUR_TURNS, true, false);
  const steps = [...legs.map(leg), last(true)];
  let n = 0;
  return (b, tick) => {
    const r = steps[n](b, tick);
    const corner = n < legs.length && legs[n].y === undefined;
    if (n < legs.length && (r === "arrived" || (r === "stuck" && corner))) {
      n += 1;
      return null;
    }
    // Its gate itself no way through (blocked, a mob in it): every log past it is the same.
    if (n < legs.length && r === "stuck") return "gate";
    return r;
  };
};

/** Whether a sheep stands clear of every protected point, inside the window they were sent
 * for. The points as they are now: a new set may land while the bot walks. */
const sheepFree = (b, e) => {
  const l = { x: Math.floor(e.location.x), y: Math.floor(e.location.y), z: Math.floor(e.location.z), dim: b.dimension.id };
  return protect.loaded && R.inWindow(protect.center, l) && !R.isProtected(l, protectedPoints(b));
};

// Sheep a shear chased till it timed out (across water, up a cliff: trial 51 chased one
// three times over), by id, left alone till the tick kept for each.
const sheepShunned = new Map();
const shunned = (e, tick) => (sheepShunned.get(e.id) ?? -Infinity) > tick;

/** A sheep the shear would take, within SHEEP_SIGHT: a penned one would end every leg. */
const sheepInSight = (b) => {
  try {
    return b.dimension
      .getEntities({ type: "minecraft:sheep", location: b.location, maxDistance: R.SHEEP_SIGHT })
      .some((e) => alive(e) && !R.shearRefusal(sheepFacts(e)) && sheepFree(b, e) && !shunned(e, system.currentTick));
  } catch {
    return false;
  }
};

const goToTask = (q, b, tick) => {
  // Across its own wall: by the gate. Shut, it walks from outside to the gate's outer spot
  // and no further, for the routine to open it from there (a flee after dark left the bot
  // shut out, and every walk home ran into the wall); from inside, a shut gate is no way.
  // A spot over open air, where the ground slopes away under it (a home on a hillside:
  // its wall's ring, gate and torch corners sit a step or two under the bed), is walked to
  // on the ground there. Trial 57 (2027-01-01, a new world) stood still at each, as a
  // walk to a height over air never arrives. Never raised: a spot under the column's top
  // (a mine, a cave, a roof) keeps its own height.
  const ground = (t) => {
    if (t?.y === undefined) return t;
    const y = standAt(b.dimension, t);
    return y != null && y < t.y && t.y - y <= R.SLOPE_DROP ? { ...t, y } : t;
  };
  const rec = wallRecord();
  const across = (rec && rec.dim === b.dimension.id ? R.gateLegs(rec, b.location, q.to) : []).map(ground);
  const comingIn = across.length > 0 && across.at(-1).x === rec.gateIn.x + 0.5 && across.at(-1).z === rec.gateIn.z + 0.5;
  const shutOut = shutBy(rec) && comingIn;
  const legs = !shutBy(rec) ? across : shutOut ? across.slice(0, -2) : [];
  const target = shutOut ? across.at(-2) : ground(q.to);
  const deadline = tick + R.goToTicks(b.location, target) + legs.length * R.homeTicks(1);
  // Only with points sent for this trip: the backend sends them just before a go_to, and
  // an older set may lack a bed or a place saved since. A reflex's walk never digs. Never
  // through its wall on the way to its gate.
  const fresh = protect.loaded && tick - protect.loadedAt <= R.PROTECT_FRESH_TICKS;
  // The gate's spots exactly; a corner (no height) roughly, and one it can't reach is passed by.
  const leg = (to) => walker(to, (pos) => Math.hypot(pos.x - to.x, pos.z - to.z) < (to.y === undefined ? R.ARRIVE_BLOCKS : 0.7), R.HOP_TRIES, R.DETOUR_TURNS, true, false);
  const far = Math.hypot(target.x - b.location.x, target.z - b.location.z) >= R.STRAIGHT_FROM;
  const steps = [...legs.map(leg), walker(target, (pos) => R.dist(pos, target) <= R.ARRIVE_BLOCKS, R.HOP_TRIES, R.DETOUR_TURNS, true, fresh && !shutOut, far)];
  // A leg of the routine's line out to sheep ends where sheep come in sight, not at its end.
  const p = loadRoutine().pending?.step;
  const looking = Boolean(p?.roam && p.verb === "go_to" && Math.abs(p.args.x - q.to.x) < 1 && Math.abs(p.args.z - q.to.z) < 1);
  let n = 0;
  let glance = tick;
  return {
    kind: "go_to",
    step(b, tick) {
      if (tick >= deadline + steps.reduce((t, w) => t + w.extra(), 0)) return ["failed", { outcome: "timeout", at: at(b) }];
      if (looking && tick - glance >= R.SIGHT_TICKS) {
        glance = tick;
        if (sheepInSight(b)) return ["done", { outcome: "sheep in sight", at: at(b) }];
      }
      const r = steps[n](b, tick);
      const corner = n < legs.length && legs[n].y === undefined;
      if ((r === "arrived" || (r === "stuck" && corner)) && n < steps.length - 1) {
        n += 1;
        return null;
      }
      if (r === "arrived") return ["done", { outcome: shutOut ? "at its gate, shut" : "arrived", at: at(b) }];
      if (r === "stuck") return ["failed", { outcome: "stuck", at: at(b) }];
      return null;
    },
  };
};

// ---- collect --------------------------------------------------------------------------

const OUTSIDE = "the bot is past the area its protected points were sent for: send the verb again";

const protectedPoints = (b) => {
  // Live respawn points of the real players online, on top of the backend's list.
  const live = [];
  for (const p of world.getAllPlayers()) {
    if (p.id === b.id) continue;
    try {
      const sp = p.getSpawnPoint?.();
      if (sp) live.push({ x: sp.x, y: sp.y, z: sp.z, dim: sp.dimension.id });
    } catch {
      // A player mid-leave has no point to read.
    }
  }
  return [...protect.points, ...live];
};

/** A block the bot broke: its drop is looked for, and one it placed is no longer its own. */
const tookBlock = (b, loc, tick) => {
  recentBreaks.push({ loc: { ...loc }, tick });
  const mine = R.parsePlaced(world.getDynamicProperty(BOT_PLACED));
  if (R.placedAt(mine, loc, b.dimension.id)) savePlaced(R.withoutSpot(mine, loc, b.dimension.id));
};

const toHotbar = (b, slot) => {
  if (slot < 0) return;
  let s = slot;
  if (s > 8) {
    inventory(b).swapItems(s, 8, inventory(b));
    s = 8;
  }
  b.selectedSlotIndex = s;
};

const collectTask = (q, b, tick) => {
  const refusal = R.collectRefusal(q.block);
  if (refusal) return { refuse: refusal };
  if (!protect.loaded) return { refuse: "protected points aren't loaded yet" };
  // Fixed here, so a chain of breaks stays within COLLECT_RANGE of where it began.
  const origin = { ...b.location, dim: b.dimension.id };
  if (!R.inWindow(protect.center, origin)) return { refuse: OUTSIDE };
  const tool = R.bestTool(q.block, slots(b));
  if (tool.missing) return { fail: `needs a ${tool.missing} or better` };
  const before = counts(b);
  const deadline = tick + R.COLLECT_MAX_S * R.TPS;
  const skip = new Set();
  const s = { phase: "find", broken: 0 };
  const drop = R.dropOf(q.block);
  const result = (b, outcome) => {
    const after = counts(b);
    const picked = {};
    if (drop) picked[drop] = Math.max(0, (after.get(drop) ?? 0) - (before.get(drop) ?? 0));
    return [s.broken > 0 ? "done" : "failed", { outcome, block: q.block, broken: s.broken, count: q.count, picked }];
  };
  const find = (b, tick) => {
    const pos = { ...b.location, dim: b.dimension.id };
    const r = R.COLLECT_RANGE;
    // Ground cover is everywhere at its own level: never from down in a cave by it (trial
    // 70 died three nights running to skeletons in one beside its spawn, after dirt).
    const below = R.SURFACE_KINDS.has(q.block.replace(/^minecraft:/, "")) ? R.SURFACE_BELOW : 16;
    const from = { x: Math.floor(origin.x) - r, y: Math.floor(origin.y) - below, z: Math.floor(origin.z) - r };
    const to = { x: Math.floor(origin.x) + r, y: Math.floor(origin.y) + 16, z: Math.floor(origin.z) + r };
    let hits = [];
    try {
      hits = [...b.dimension.getBlocks(new BlockVolume(from, to), { includeTypes: [R.full(q.block)] }, true).getBlockLocationIterator()];
    } catch {
      hits = [];
    }
    let target;
    let stand;
    for (const c of R.candidates({ origin, here: pos, center: protect.center }, hits, protectedPoints(b), skip)) {
      const col = R.standBy(pos, c);
      const y = standAt(b.dimension, col);
      const faces = R.FACES.map(([dx, dy, dz]) => b.dimension.getBlock({ x: c.x + dx, y: c.y + dy, z: c.z + dz })?.typeId);
      if (R.reachable(c, y, faces)) {
        target = c;
        stand = { ...col, y };
        break;
      }
      // Out of reach (a tall trunk's top, a buried ore): never looked at again this verb.
      skip.add(`${c.x},${c.y},${c.z}`);
    }
    if (!target) return result(b, `no more ${q.block} in reach within ${R.COLLECT_RANGE} blocks`);
    const center = { x: target.x + 0.5, y: target.y + 0.5, z: target.z + 0.5 };
    Object.assign(s, {
      phase: "walk",
      target,
      // One try, straight: a block the bot can't get to is skipped, not walked at again,
      // and a detour beside a block a few steps off is no way to reach it. Across its own
      // wall by the gate first: trial 25 (2026-12-31) stood in its home with a tree five
      // blocks off beyond the wall, walked straight into the wall at every log, and stopped
      // with no wood for a pickaxe.
      walk: throughGate(b, stand, (far) =>
        far
          ? walker(stand, (p) => R.dist(p, center) <= R.REACH + 0.5)
          : walker(stand, (p) => R.dist(p, center) <= R.REACH + 0.5, 1, [0], false),
      ),
    });
    return null;
  };
  const steps = {
    find,
    walk(b, tick) {
      const r = s.walk(b, tick);
      if (r === "gate") return result(b, "its gate is blocked");
      if (r === "stuck") {
        skip.add(`${s.target.x},${s.target.y},${s.target.z}`);
        s.phase = "find";
      } else if (r === "arrived") {
        const best = R.bestTool(q.block, slots(b));
        toHotbar(b, best.slot ?? -1);
        b.lookAtBlock?.(s.target);
        b.breakBlock(s.target);
        Object.assign(s, { phase: "break", since: tick });
      }
      return null;
    },
    break(b, tick) {
      if (R.isAir(b.dimension.getBlock(s.target)?.typeId)) {
        s.broken += 1;
        tookBlock(b, s.target, tick);
        Object.assign(s, { phase: "pickup", since: tick, chasing: null });
      } else if (tick - s.since > R.BREAK_MAX_TICKS) {
        b.stopBreakingBlock?.();
        skip.add(`${s.target.x},${s.target.y},${s.target.z}`);
        s.phase = "find";
      }
      return null;
    },
    pickup(b, tick) {
      const drops = dropsNear(b, tick);
      if (!drops.length || tick - s.since > R.PICKUP_TICKS * 2) {
        if (s.broken >= q.count) return result(b, "count reached");
        s.phase = "find";
        return null;
      }
      const [nearest] = drops.sort((a, b2) => R.dist(b.location, a.location) - R.dist(b.location, b2.location));
      b.navigateToLocation(nearest.location);
      return null;
    },
  };
  return {
    kind: "collect",
    step(b, tick) {
      if (tick >= deadline) return result(b, "timeout");
      return steps[s.phase](b, tick);
    },
    cancel(b) {
      b.stopBreakingBlock?.();
    },
  };
};

/** Items lying within reach of a block the bot broke in the last 30 s: never anything
 * else on the ground, such as what a player dropped when they died. */
const dropsNear = (b, tick) => {
  while (recentBreaks.length && tick - recentBreaks[0].tick > R.DROP_TICKS) recentBreaks.shift();
  const out = [];
  for (const br of recentBreaks) {
    const c = { x: br.loc.x + 0.5, y: br.loc.y + 0.5, z: br.loc.z + 0.5 };
    for (const e of b.dimension.getEntities({ type: "minecraft:item", location: c, maxDistance: R.DROP_REACH })) {
      out.push(e);
    }
  }
  return out;
};

// ---- craft, place, say, eat, flee -----------------------------------------------------

const near = (b, ids, reach) => {
  const p = b.location;
  const from = { x: Math.floor(p.x) - reach, y: Math.floor(p.y) - reach, z: Math.floor(p.z) - reach };
  const to = { x: Math.floor(p.x) + reach, y: Math.floor(p.y) + reach, z: Math.floor(p.z) + reach };
  try {
    const it = b.dimension.getBlocks(new BlockVolume(from, to), { includeTypes: ids.map(R.full) }, true);
    return [...it.getBlockLocationIterator()].length > 0;
  } catch {
    return false;
  }
};

const takeItems = (inv, id, n) => {
  let left = n;
  for (let i = 0; i < inv.size && left > 0; i++) {
    const it = inv.getItem(i);
    if (!it || it.typeId !== R.full(id)) continue;
    const k = Math.min(left, it.amount);
    left -= k;
    // Bedrock refuses an amount under 1: a used-up stack is emptied, never set to 0.
    if (it.amount > k) {
      it.amount -= k;
      inv.setItem(i, it);
    } else {
      inv.setItem(i, undefined);
    }
  }
};

/** One craft into the inventory: true when all of it fit (the rest is dropped). */
const give = (b, inv, plan) => {
  for (const [id, n] of plan.take) takeItems(inv, id, n);
  const [item, n] = plan.give;
  const rest = inv.addItem(new ItemStack(R.full(item), n));
  if (rest) b.dimension.spawnItem(rest, b.location);
  return !rest;
};

/** A wooden sword for a bot with no weapon, made at a crafting table from what it carries.
 * On the box an unarmed bot could only run from every zombie that hit it, the zombie
 * followed, and it died three times in one night; armed, the defend reflex fights back.
 * Never from `keep` (what a craft just made, which the goal asked for). Answers what it
 * made, or undefined. */
const armIfBare = (b, keep) => {
  if (R.bestWeapon(slots(b)) || !near(b, ["crafting_table"], R.TABLE_REACH)) return undefined;
  const inv = inventory(b);
  // Room for what the chain makes on the way, so no step runs on planks that were dropped.
  if (inv.size - slots(b).length < 2) return undefined;
  const have = counts(b);
  if (keep) have.set(keep[0], Math.max(0, (have.get(keep[0]) ?? 0) - keep[1]));
  const plans = R.armPlan(have);
  if (!plans) return undefined;
  for (const p of plans) if (!give(b, inv, p)) return undefined;
  return "wooden_sword";
};

const craft = (q, b) => {
  const plan = R.planCraft(q.item, q.count, counts(b));
  if (plan.unknown) return ["failed", { why: `no recipe for ${plan.unknown}` }];
  if (plan.missing) {
    const what = plan.missing.map((m) => `${m.n} ${m.need} (has ${m.have})`).join(", ");
    return ["failed", { why: `missing ${what}`, item: plan.item, missing: plan.missing }];
  }
  if (plan.grid === 3 && !near(b, ["crafting_table"], R.TABLE_REACH)) {
    return ["failed", { why: `${plan.item} needs a crafting table within ${R.TABLE_REACH} blocks`, item: plan.item }];
  }
  give(b, inventory(b), plan);
  const [item, n] = plan.give;
  const armed = armIfBare(b, plan.give);
  return ["done", { item, made: n, crafts: plan.crafts, ...(armed ? { armed } : {}) }];
};

const savePlaced = (entries) => world.setDynamicProperty(BOT_PLACED, JSON.stringify(entries.slice(-PLACED_MAX)));

/** The record, less any spot in the bot's dimension whose block is no longer the kind it
 * placed (a player broke it and may have put their own there), which is dropped for good. */
const placedSpots = (b) => {
  const all = R.parsePlaced(world.getDynamicProperty(BOT_PLACED));
  const kept = R.stillPlaced(all, b.dimension.id, (e) => {
    try {
      return b.dimension.getBlock({ x: e[0], y: e[1], z: e[2] })?.typeId;
    } catch {
      return undefined;
    }
  });
  if (kept.length !== all.length) savePlaced(kept);
  return kept;
};

const placeCheck = (b, spot) => {
  if (!R.inWindow(protect.center, { ...spot, dim: b.dimension.id })) {
    return { refuse: "that spot is past the area the protected points were sent for" };
  }
  if (R.isProtected({ ...spot, dim: b.dimension.id }, protectedPoints(b))) {
    return { refuse: `that spot is within ${R.PROTECT_RADIUS} blocks of a protected point` };
  }
  if (!R.isOpen(b.dimension.getBlock(spot)?.typeId)) return { fail: "that spot isn't empty, and the bot never removes a block to place one" };
  const below = { x: spot.x, y: spot.y - 1, z: spot.z };
  const mine = Boolean(R.placedAt(placedSpots(b), below, b.dimension.id));
  const touch = R.touchRefusal(b.dimension.getBlock(below)?.typeId, mine);
  return touch ? { fail: touch } : null;
};

/** A bed's head goes on the next block the bot faces: it gets the same checks. */
const bedHeadCheck = (b, spot) => {
  const f = R.facing(b.getViewDirection());
  return placeCheck(b, { x: spot.x + f.dx, y: spot.y, z: spot.z + f.dz });
};

/** A chest beside another pairs with it, and that one may be a player's: never there. */
const chestBesideCheck = (b, spot) => {
  for (const [dx, dz] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
    const id = b.dimension.getBlock({ x: spot.x + dx, y: spot.y, z: spot.z + dz })?.typeId;
    if (R.isChest(id)) return { fail: "a chest there would join the one beside it" };
  }
  return null;
};

const placeTask = (q, b) => {
  const refusal = R.placeRefusal(q.block);
  if (refusal) return { refuse: refusal };
  if (!protect.loaded) return { refuse: "protected points aren't loaded yet" };
  const slot = slots(b).find((s) => s.typeId === R.full(q.block));
  if (!slot) return { fail: `no ${q.block} in the inventory` };
  const where = R.placeSpot(b.location, b.getViewDirection(), q.at);
  if (where.why) return { fail: where.why };
  // "Ahead" falls back to the bot's sides and back: the first spot that passes wins, and
  // when none does, the answer is the first spot's reason.
  let first;
  const tries = [];
  const wall = wallRecord();
  for (const s of where.spots) {
    // Never in the home's gateway, which the gate needs clear.
    if (wall?.dim === b.dimension.id && R.inGateway(wall, s)) {
      first ??= { fail: "that spot is the home's gateway" };
      continue;
    }
    const why = placeCheck(b, s) ?? (R.isBed(q.block) ? bedHeadCheck(b, s) : null) ?? (R.isChest(q.block) ? chestBesideCheck(b, s) : null);
    if (why) {
      first ??= why;
      continue;
    }
    // Onto the block below; where the spot holds ground cover, onto the cover first, as a
    // player clicking leaf litter replaces it. On the box a crafting table aimed at the
    // block under a forest-floor spot was used and never appeared.
    const below = { x: s.x, y: s.y - 1, z: s.z };
    // Not snow: only a single layer is replaced, and a deeper one would take the block on top.
    const cover = b.dimension.getBlock(s)?.typeId;
    if (R.isCover(cover) && !/snow_layer$/.test(cover)) tries.push({ spot: s, on: s });
    tries.push({ spot: s, on: below });
  }
  if (!tries.length) return first;
  toHotbar(b, slot.slot);
  let i = 0;
  let used = false;
  let waited = false;
  const use = () => {
    used = b.useItemInSlotOnBlock(b.selectedSlotIndex, tries[i].on, Direction.Up) || used;
    waited = false;
  };
  use();
  return {
    kind: "place",
    step(b) {
      if (!waited) {
        waited = true;
        return null;
      }
      const { spot } = tries[i];
      const got = b.dimension.getBlock(spot)?.typeId;
      if (R.isOpen(got)) {
        if (i + 1 < tries.length) {
          i += 1;
          use();
          return null;
        }
        const under = b.dimension.getBlock({ x: spot.x, y: spot.y - 1, z: spot.z })?.typeId?.replace(/^minecraft:/, "");
        const why = used ? "the game didn't place it" : "the game refused the placement";
        const tried = new Set(tries.map((t) => `${t.spot.x},${t.spot.y},${t.spot.z}`)).size;
        return ["failed", { why, at: spot, tried, ...(under ? { under } : {}) }];
      }
      const dim = b.dimension.id;
      savePlaced([...R.withoutSpot(placedSpots(b), spot, dim), R.placedEntry(spot, dim, got)]);
      const placed = got.replace(/^minecraft:/, "");
      const armed = placed === "crafting_table" ? armIfBare(b) : undefined;
      // A bed it placed is its home: respawn there, as a player who slept in it would.
      // Until it sleeps the game's spawn is the world's, and on the box (2026-12-30) a
      // bot that died 200 blocks from home walked back at night and died twice more.
      let spawn;
      if (R.isHomeBed(placed)) {
        // A bed it placed is the home a run takes: the last run's is forgotten, which is
        // how a home moves on purpose (a fresh run keeps it otherwise).
        const st = loadRoutine();
        if (st.home) world.setDynamicProperty(ROUTINE, JSON.stringify({ ...st, home: null }));
        try {
          const at = b.location;
          b.setSpawnPoint({ x: Math.floor(at.x), y: Math.floor(at.y), z: Math.floor(at.z), dimension: b.dimension });
          spawn = true;
        } catch {
          spawn = false;
        }
      }
      return ["done", { placed, at: spot, ...(armed ? { armed } : {}), ...(spawn === undefined ? {} : { spawn }) }];
    },
  };
};

const eatTask = (b, tick) => {
  const food = R.bestFood(slots(b));
  if (!food) return { fail: "no food" };
  if ((hunger(b) ?? 0) >= 20) return { fail: "not hungry" };
  const id = food.typeId;
  const had = counts(b).get(id.replace(/^minecraft:/, "")) ?? 0;
  toHotbar(b, food.slot);
  b.useItemInSlot(b.selectedSlotIndex);
  const until = tick + R.EAT_TICKS;
  return {
    kind: "eat",
    step(b, tick) {
      if (tick < until) return null;
      b.stopUsingItem?.();
      const now = counts(b).get(id.replace(/^minecraft:/, "")) ?? 0;
      if (now < had) return ["done", { ate: id.replace(/^minecraft:/, ""), hunger: hunger(b) ?? null }];
      return ["failed", { why: "couldn't eat", item: id.replace(/^minecraft:/, "") }];
    },
    cancel(b) {
      b.stopUsingItem?.();
    },
  };
};

const fleeTask = (b, creeper, tick, kind = "flee") => {
  // From a creeper only: a zombie's fight harms no blocks.
  const home = kind === "flee" ? R.homeOf(placedSpots(b), b.dimension.id)?.bed : undefined;
  const target = R.fleeFrom(b.location, creeper, home);
  const step = walker(target, (pos) => R.dist(pos, target) <= R.ARRIVE_BLOCKS);
  const until = tick + R.FLEE_MAX_TICKS;
  return {
    kind,
    step(b, tick) {
      const r = step(b, tick);
      const far = R.dist(b.location, creeper) > R.FLEE_TO;
      if (r === "arrived" || far) return ["done", { outcome: "got away", at: at(b) }];
      if (r === "stuck" || tick >= until) return ["failed", { outcome: "couldn't get away", at: at(b) }];
      return null;
    },
  };
};

// ---- smelt --------------------------------------------------------------------------

const FURNACES = ["furnace", "lit_furnace"];

/** The nearest furnace within reach that the bot placed itself: the only container it
 * opens (§B1 "No griefing"). */
const ownFurnace = (b) => ownBlock(b, FURNACES, R.isFurnace);

/** The nearest block of these ids within reach that the bot placed itself, on the record
 * and still that kind of block. */
const ownBlock = (b, ids, is) => {
  const p = b.location;
  const r = R.TABLE_REACH;
  const from = { x: Math.floor(p.x) - r, y: Math.floor(p.y) - r, z: Math.floor(p.z) - r };
  const to = { x: Math.floor(p.x) + r, y: Math.floor(p.y) + r, z: Math.floor(p.z) + r };
  let hits = [];
  try {
    hits = [...b.dimension.getBlocks(new BlockVolume(from, to), { includeTypes: ids.map(R.full) }, true).getBlockLocationIterator()];
  } catch {
    return undefined;
  }
  const mine = placedSpots(b);
  const dim = b.dimension.id;
  return hits
    .filter((h) => {
      const e = R.placedAt(mine, h, dim);
      return e && is(e[4]) && is(b.dimension.getBlock(h)?.typeId);
    })
    .sort((a, c) => R.dist(p, a) - R.dist(p, c))[0];
};

// ---- the bot's own chests and bed (B2b) ---------------------------------------------

const ownChest = (b) => {
  const loc = ownBlock(b, ["chest"], R.isChest);
  if (!loc) return { fail: `needs a chest it placed within ${R.TABLE_REACH} blocks` };
  let box;
  try {
    box = b.dimension.getBlock(loc)?.getComponent?.("minecraft:inventory")?.container;
  } catch {
    box = undefined;
  }
  if (!box) return { fail: "the chest's container can't be reached from a script on this server" };
  // Paired with a chest beside it, the container is both halves, and the other may be a
  // player's: the bot opens only a single chest of its own.
  if (box.size !== R.CHEST_SLOTS) return { fail: "its chest is joined to another chest; it opens only a single chest of its own" };
  return { loc, box };
};

const tally = (into, id, n) => {
  const k = id.replace(/^minecraft:/, "");
  into[k] = (into[k] ?? 0) + n;
};

const chestCobble = (items) => items.filter((it) => it.typeId === "minecraft:cobblestone").reduce((n, it) => n + it.amount, 0);

/** Everything it can of the slots into its chest. Moved, left and thrown away by id. */
const deposit = (q, b) => {
  const chest = ownChest(b);
  if (chest.fail) return ["failed", { why: chest.fail }];
  const inv = inventory(b);
  const moved = {};
  const left = {};
  const thrown = {};
  const box = chest.box;
  const held = () => [...Array(box.size).keys()].map((slot) => ({ slot, it: box.getItem(slot) })).filter((e) => e.it).map((e) => ({ slot: e.slot, typeId: e.it.typeId, amount: e.it.amount }));
  // Rubble last: what's worth more goes in first, into the room the chest's rubble makes.
  const order = R.depositSlots(slots(b), q.items).sort((a, c) => Number(R.isRubble(inv.getItem(a)?.typeId)) - Number(R.isRubble(inv.getItem(c)?.typeId)));
  for (const slot of order) {
    const it = inv.getItem(slot);
    if (!it) continue;
    let rest = box.addItem(it);
    // Full: rubble in the pack goes; anything else takes the place of the chest's rubble,
    // as cobblestone does while the chest is short of its RUBBLE_KEEP.
    const worth = (r) => !R.isRubble(r.typeId) || (r.typeId === "minecraft:cobblestone" && chestCobble(held()) < R.RUBBLE_KEEP);
    while (rest && worth(rest)) {
      const out = R.rubbleSlot(held());
      if (out < 0) break;
      const gone = box.getItem(out);
      tally(thrown, gone.typeId, gone.amount);
      box.setItem(out, undefined);
      rest = box.addItem(rest);
    }
    const kept = rest && worth(rest) ? rest : undefined;
    if (rest && !kept) tally(thrown, rest.typeId, rest.amount);
    inv.setItem(slot, kept);
    tally(moved, it.typeId, it.amount - (rest?.amount ?? 0));
    if (kept) tally(left, kept.typeId, kept.amount);
  }
  for (const k of Object.keys(moved)) if (!moved[k]) delete moved[k];
  const extra = { ...(Object.keys(left).length ? { left } : {}), ...(Object.keys(thrown).length ? { thrown } : {}) };
  if (!Object.keys(moved).length && !Object.keys(thrown).length) {
    return ["failed", { why: Object.keys(left).length ? "the chest is full" : "nothing to put away", at: chest.loc }];
  }
  return ["done", { moved, ...extra, at: chest.loc }];
};

/** Up to `count` of an item from its chest. */
const withdraw = (q, b) => {
  const chest = ownChest(b);
  if (chest.fail) return ["failed", { why: chest.fail }];
  const want = R.full(q.item);
  const inv = inventory(b);
  let got = 0;
  for (let i = 0; i < chest.box.size && got < q.count; i++) {
    const it = chest.box.getItem(i);
    if (!it || it.typeId !== want) continue;
    const k = Math.min(q.count - got, it.amount);
    // A clone: a stack's enchantments, wear and contents come with it.
    const part = it.clone();
    part.amount = k;
    const rest = inv.addItem(part);
    const took = k - (rest?.amount ?? 0);
    if (it.amount > took) {
      it.amount -= took;
      chest.box.setItem(i, it);
    } else {
      chest.box.setItem(i, undefined);
    }
    got += took;
    if (rest) break;
  }
  if (!got) return ["failed", { why: `no ${q.item} in the chest, or no room for it`, item: q.item, at: chest.loc }];
  return ["done", { item: q.item, count: got, at: chest.loc }];
};

const hostileNear = (b, d) => {
  try {
    return b.dimension
      .getEntities({ location: b.location, maxDistance: d })
      .some((e) => e.id !== b.id && R.HOSTILE.has(e.typeId.replace(/^minecraft:/, "")));
  } catch {
    return false;
  }
};

/** Lie down in its own bed and wait: the night passes (alone, or when every player
 * sleeps), or it stays in bed for the players still up. Box check 2026-12-30: a
 * SimulatedPlayer's bed use put it to sleep and, alone, skipped the night. */
const sleepTask = (b, tick) => {
  // Its home bed or a straw bed it put down for the night, the nearer.
  const bed = ownBlock(b, ["bed", "straw_bed"], R.isBed);
  if (!bed) return { fail: `needs a bed it placed within ${R.TABLE_REACH} blocks` };
  if (hostileNear(b, R.SLEEP_HOSTILE_NEAR)) return { fail: `a hostile mob is within ${R.SLEEP_HOSTILE_NEAR} blocks` };
  b.interactWithBlock(bed, Direction.Up);
  const from = world.getTimeOfDay();
  let lay = false;
  const wake = (b) => {
    // Moving a sleeper gets it out of bed, so no later walk starts from a bed.
    if (b.isSleeping) b.teleport(b.location);
  };
  return {
    kind: "sleep",
    step(b, now) {
      const sleeping = Boolean(b.isSleeping);
      if (sleeping) lay = true;
      if (!lay && now - tick >= R.SLEEP_START_TICKS) {
        return ["failed", { why: "the game didn't let it sleep: only at night or in a storm, and close to the bed", at: bed }];
      }
      if (lay && !sleeping) {
        const skipped = R.nightSkipped(from, world.getTimeOfDay(), now - tick);
        if (skipped) return ["done", { outcome: "slept", skipped, at: bed }];
        return ["failed", { why: "woken before the night passed", skipped, at: bed }];
      }
      if (lay && now - tick >= R.SLEEP_WAIT_TICKS) {
        wake(b);
        return ["failed", { why: "the night goes on: players still up", skipped: false, at: bed }];
      }
      return null;
    },
    cancel(b) {
      wake(b);
    },
  };
};

const furnaceContainer = (b, loc) => {
  try {
    const block = b.dimension.getBlock(loc);
    if (!FURNACES.includes(String(block?.typeId).replace(/^minecraft:/, ""))) return undefined;
    return block.getComponent?.("minecraft:inventory")?.container ?? null;
  } catch {
    return null;
  }
};

/** Moves a furnace slot's stack into the bot's inventory, putting back what doesn't fit.
 * Returns how many moved. */
const takeOut = (b, container, slot) => {
  const it = container.getItem(slot);
  if (!it) return 0;
  const rest = inventory(b).addItem(it);
  container.setItem(slot, rest);
  return it.amount - (rest?.amount ?? 0);
};

const smeltTask = (q, b, tick) => {
  const plan = R.planSmelt(q.item, q.count, counts(b));
  if (plan.unknown) return { fail: `no smelting recipe for ${plan.unknown}` };
  if (plan.missing) {
    const [m] = plan.missing;
    return { fail: `missing ${m.n} ${m.need} (has ${m.have})` };
  }
  if (plan.nofuel) return { fail: "no fuel: coal, charcoal, planks, logs or sticks" };
  const loc = ownFurnace(b);
  if (!loc) return { fail: `needs a furnace it placed within ${R.TABLE_REACH} blocks` };
  const box = furnaceContainer(b, loc);
  // B1b's box check: whether a furnace block answers minecraft:inventory on this build.
  if (!box) return { fail: "the furnace's container can't be reached from a script on this server" };
  // Its own furnace: whatever an earlier run left in it comes back to the bot first.
  for (const slot of [R.FURNACE_INPUT, R.FURNACE_FUEL, R.FURNACE_OUTPUT]) takeOut(b, box, slot);
  if ([R.FURNACE_INPUT, R.FURNACE_FUEL].some((slot) => box.getItem(slot))) {
    return { fail: "the furnace isn't empty and the inventory is full" };
  }
  const inv = inventory(b);
  takeItems(inv, plan.input, plan.count);
  takeItems(inv, plan.fuel, plan.fuelN);
  box.setItem(R.FURNACE_INPUT, new ItemStack(R.full(plan.input), plan.count));
  box.setItem(R.FURNACE_FUEL, new ItemStack(R.full(plan.fuel), plan.fuelN));
  const s = { made: 0, grew: tick, start: tick };
  const settle = (b) => {
    const now = furnaceContainer(b, loc);
    if (!now) return false;
    s.made += takeOut(b, now, R.FURNACE_OUTPUT);
    takeOut(b, now, R.FURNACE_INPUT);
    takeOut(b, now, R.FURNACE_FUEL);
    return true;
  };
  const fields = (outcome) => ({ outcome, item: plan.input, output: plan.output, made: s.made, fuel: plan.fuel });
  return {
    kind: "smelt",
    step(b, tick) {
      // Still on the record (no break or blast took it), and still a furnace.
      const entry = R.placedAt(R.parsePlaced(world.getDynamicProperty(BOT_PLACED)), loc, b.dimension.id);
      const now = entry && R.isFurnace(entry[4]) ? furnaceContainer(b, loc) : undefined;
      if (!now) return [s.made > 0 ? "done" : "failed", fields("the furnace is gone")];
      const got = takeOut(b, now, R.FURNACE_OUTPUT);
      s.made += got;
      const inputLeft = now.getItem(R.FURNACE_INPUT)?.amount ?? 0;
      // Input going down is cooking too, even when the output can't be taken out.
      if (got > 0 || inputLeft < (s.input ?? plan.count)) s.grew = tick;
      s.input = inputLeft;
      const end = R.smeltStep({
        made: s.made,
        target: plan.count,
        inputLeft,
        outputLeft: now.getItem(R.FURNACE_OUTPUT)?.amount ?? 0,
        fuelLeft: now.getItem(R.FURNACE_FUEL)?.amount ?? 0,
        stallTicks: tick - s.grew,
        elapsed: tick - s.start,
      });
      if (!end) return null;
      settle(b);
      return [end.status, fields(end.outcome)];
    },
    cancel(b) {
      settle(b);
    },
  };
};

// ---- attack and follow ----------------------------------------------------------------

const tamed = (e) => {
  try {
    return Boolean(e.getComponent?.("minecraft:is_tamed") || e.getComponent?.("minecraft:tameable")?.isTamed);
  } catch {
    return false;
  }
};

const alive = (e) => {
  try {
    if (!e?.isValid) return false;
    const h = e.getComponent?.("minecraft:health");
    return h ? h.currentValue > 0 : true;
  } catch {
    return false;
  }
};

const facts = (b, e) => ({ typeId: e.typeId, nameTag: e.nameTag, tamed: tamed(e), isBot: e.id === b.id });

/** Walks at an entity: straight at it, or when that path is partial (B0: farther than about
 * 20 blocks), one hop toward where it stands. */
const chase = (b, e) => {
  const nav = b.navigateToEntity(e);
  if (nav?.isFullPath) return;
  const col = R.hopToward(b.location, e.location);
  b.navigateToLocation({ x: col.x, y: standAt(b.dimension, col) ?? e.location.y, z: col.z });
};

/** A fight with one entity, until it dies, is lost, the bot's health runs low or 30 s pass.
 * The target rules are checked again every step, since a mob can be named or tamed. */
const fightTask = (b, target, tick, kind = "attack") => {
  const weapon = R.bestMelee(slots(b));
  if (weapon) toHotbar(b, weapon.slot);
  const mob = target.typeId.replace(/^minecraft:/, "");
  const s = { hits: 0, hit: -Infinity, nav: -Infinity, start: tick, died: false };
  const id = target.id;
  return {
    kind,
    creeper: mob === "creeper",
    // From the entityDie subscription: the game's word that this target died.
    onDeath(deadId) {
      if (deadId === id) s.died = true;
    },
    step(b, tick) {
      const valid = Boolean(target.isValid);
      const dead = s.died || (valid && !alive(target));
      const up = valid && !dead;
      if (up) {
        const why = R.targetRefusal(facts(b, target));
        if (why) return ["failed", { outcome: why, mob, hits: s.hits }];
      }
      const d = up ? R.dist(b.location, target.location) : 0;
      const end = R.fightStep({ alive: up, dead, d, health: healthOf(b), elapsed: tick - s.start });
      if (end) return [end.status, { outcome: end.outcome, mob, hits: s.hits }];
      if (d > R.ATTACK_REACH) {
        if (tick - s.nav >= R.RENAV_TICKS) {
          chase(b, target);
          s.nav = tick;
        }
        return null;
      }
      if (tick - s.hit >= R.ATTACK_GAP_TICKS) {
        b.lookAtEntity?.(target);
        if (b.attackEntity(target)) s.hits += 1;
        s.hit = tick;
      }
      return null;
    },
  };
};

/** A creeper hit with a sword, then backed off from out of its fuse's reach (away from home,
 * as a flee goes), and closed on again: until it dies, blows up, is lost or health runs low. */
const strikeTask = (b, target, tick) => {
  const weapon = R.bestWeapon(slots(b));
  if (weapon?.kind !== "sword") return { fail: "no sword" };
  if (R.targetRefusal(facts(b, target))) return { fail: R.targetRefusal(facts(b, target)) };
  toHotbar(b, weapon.slot);
  const home = R.homeOf(placedSpots(b), b.dimension.id)?.bed;
  const s = { hits: 0, out: null, since: tick, nav: -Infinity, start: tick, died: false };
  const id = target.id;
  return {
    kind: "strike",
    creeper: true,
    onDeath(deadId) {
      if (deadId === id) s.died = true;
    },
    step(b, tick) {
      const valid = Boolean(target.isValid);
      const dead = s.died || (valid && !alive(target));
      const up = valid && !dead;
      const d = up ? R.dist(b.location, target.location) : 0;
      // Gone without a death after a hit: blown up, which ends it as well.
      if (!valid && !s.died) return ["done", { outcome: "it blew up", mob: "creeper", hits: s.hits }];
      const end = R.fightStep({ alive: up, dead, d, health: healthOf(b), elapsed: tick - s.start });
      if (end) return [end.status, { outcome: end.outcome, mob: "creeper", hits: s.hits }];
      // Hurt past what a blast leaves it alive at: the reflex flees from here on.
      if (healthOf(b) < R.STRIKE_HEALTH) return ["failed", { outcome: "health low", mob: "creeper", hits: s.hits }];
      if (s.out) {
        const r = s.out(b, tick);
        if (d < R.STRIKE_OFF && r === null && tick - s.since < R.STRIKE_OFF_TICKS) return null;
        b.stopMoving?.();
        s.out = null;
        s.nav = -Infinity;
      }
      if (d > R.ATTACK_REACH) {
        if (tick - s.nav >= R.RENAV_TICKS) {
          chase(b, target);
          s.nav = tick;
        }
        return null;
      }
      b.lookAtEntity?.(target);
      if (b.attackEntity(target)) s.hits += 1;
      const away = R.fleeFrom(b.location, target.location, home);
      s.out = walker(away, (pos) => R.dist(pos, away) <= R.ARRIVE_BLOCKS);
      s.since = tick;
      return null;
    },
  };
};

const attackTask = (q, b, tick) => {
  const weapon = R.bestWeapon(slots(b));
  const refusal = R.attackRefusal(q.mob, weapon);
  if (refusal) return { refuse: refusal };
  if (healthOf(b) < R.LOW_HEALTH) return { fail: `the bot's health is under ${R.LOW_HEALTH}` };
  let found = [];
  try {
    found = b.dimension.getEntities({ type: R.full(q.mob), location: b.location, maxDistance: R.ATTACK_RANGE });
  } catch {
    found = [];
  }
  const [target] = found
    .filter((e) => alive(e) && !R.targetRefusal(facts(b, e)))
    .sort((a, c) => R.dist(b.location, a.location) - R.dist(b.location, c.location));
  if (!target) return { fail: `no ${q.mob} the bot may attack within ${R.ATTACK_RANGE} blocks` };
  return fightTask(b, target, tick);
};

const has = (e, c) => {
  try {
    return Boolean(e.getComponent?.(c));
  } catch {
    return false;
  }
};
const sheepFacts = (e) => ({
  typeId: e.typeId,
  nameTag: e.nameTag,
  tamed: tamed(e),
  sheared: has(e, "minecraft:is_sheared"),
  baby: has(e, "minecraft:is_baby"),
});
const woolHeld = (b) => slots(b).reduce((n, it) => n + (R.isWool(it.typeId) ? it.amount : 0), 0);

/** Item entities near a spot, as [entity, typeId]: nothing on the ground is read wrong. */
const itemsNear = (b, spot, reach) => {
  try {
    return b.dimension
      .getEntities({ type: "minecraft:item", location: spot, maxDistance: reach })
      .map((e) => [e, e.getComponent("minecraft:item")?.itemStack?.typeId]);
  } catch {
    return [];
  }
};

/** Wool from the nearest sheep the bot may (§B2b): never one near a protected point (a
 * player's pen by their bed or place). It walks to it and shears it, or with no shears
 * kills it (the owner, 2027-01-01: "it doesn't need shears, just kill the sheep"), then
 * walks over the wool that fell from it, never what already lay there. */
const shearTask = (b, tick) => {
  const kill = !slots(b).some((it) => it.typeId === "minecraft:shears");
  if (!protect.loaded) return { refuse: "protected points aren't loaded yet" };
  let found = [];
  try {
    found = b.dimension.getEntities({ type: "minecraft:sheep", location: b.location, maxDistance: R.SHEEP_SIGHT });
  } catch {
    found = [];
  }
  const free = (e) => sheepFree(b, e);
  const [sheep] = found
    .filter((e) => alive(e) && !R.shearRefusal(sheepFacts(e)) && free(e) && !shunned(e, tick))
    .sort((a, c) => R.dist(b.location, a.location) - R.dist(b.location, c.location));
  if (!sheep) {
    // Wooly ones it gave up on (across water, off the points' area) aren't shorn ones: the
    // routine walks on from them rather than wait for wool to grow back.
    const far = found.some((e) => alive(e) && !R.shearRefusal(sheepFacts(e)));
    // Nor are lambs, named or tamed ones: only a shorn sheep grows wool back soon, and a
    // wild world has none (trial 68 waited a whole afternoon among lambs).
    const shorn = found.some((e) => alive(e) && free(e) && !shunned(e, tick) && R.shearRefusal(sheepFacts(e)) === R.SHORN);
    const why = far ? ": the ones near can't be reached" : shorn ? "" : ": none near will grow wool soon";
    return { fail: `no sheep the bot may shear within ${R.SHEEP_SIGHT} blocks${why}` };
  }
  const before = woolHeld(b);
  const s = { nav: -Infinity, shornAt: undefined, spot: undefined, lying: undefined, hit: -Infinity, hits: 0, last: undefined };
  const sheared = () => ["done", { outcome: kill ? "killed" : "sheared", count: Math.max(0, woolHeld(b) - before) }];
  return {
    kind: "shear",
    step(b, now) {
      if (s.shornAt !== undefined) {
        // Only wool that wasn't lying there before the shear: the sheep's own.
        const wool = itemsNear(b, s.spot, R.SHEAR_DROP_REACH)
          .filter(([e, id]) => R.isWool(id) && !s.lying.has(e.id))
          .sort((a, c) => R.dist(b.location, a[0].location) - R.dist(b.location, c[0].location));
        // A killed sheep drops its wool only once its death has played out, a second on (trial
        // 50 on the box: a kill looked at once, found none and walked off with nothing).
        const settled = !kill || now - s.shornAt >= R.DEATH_DROP_TICKS;
        if ((!wool.length && settled) || now - s.shornAt >= R.SHEAR_PICKUP_TICKS + (kill ? R.DEATH_DROP_TICKS : 0)) return sheared();
        if (!wool.length) return null;
        if (now - s.nav >= R.RENAV_TICKS) {
          const l = wool[0][0].location;
          b.navigateToLocation({ x: l.x, y: l.y, z: l.z });
          s.nav = now;
        }
        return null;
      }
      // A kill in the last ticks still has its wool picked up.
      if (kill && s.hits > 0 && (!sheep.isValid || !alive(sheep))) {
        // Dead where it was last hit: its wool lies there.
        s.shornAt = now;
        s.spot = s.last;
        return null;
      }
      if (now - tick >= (kill ? R.KILL_TICKS : R.SHEAR_TICKS)) {
        sheepShunned.set(sheep.id, now + R.SHUN_TICKS);
        return ["failed", { outcome: "timeout", at: at(b) }];
      }
      if (!sheep.isValid || !alive(sheep)) return ["failed", { outcome: "the sheep went away" }];
      // Where it is now: a hit knocks it back, and it dies where the last one sent it.
      if (kill && s.hits > 0) s.last = { ...sheep.location };
      const why = R.shearRefusal(sheepFacts(sheep));
      if (why) return ["failed", { outcome: why }];
      // A sheep can wander into a pen while the bot walks after it.
      if (!free(sheep)) {
        // Past the area the points were sent for is no pen, only ground the bot knows
        // nothing of yet: trial 53 lost two tries to sheep that ran off the edge when hit.
        const l = { x: Math.floor(sheep.location.x), z: Math.floor(sheep.location.z), dim: b.dimension.id };
        if (protect.loaded && !R.inWindow(protect.center, l)) return ["failed", { outcome: "the sheep ran past the protected points' area" }];
        return ["failed", { outcome: "the sheep went near a protected point" }];
      }
      if (R.dist(b.location, sheep.location) > R.SHEAR_REACH) {
        if (now - s.nav >= R.RENAV_TICKS) {
          chase(b, sheep);
          s.nav = now;
        }
        return null;
      }
      b.stopMoving();
      // What lay about before it: never taken for the sheep's own wool.
      s.lying ??= new Set(itemsNear(b, sheep.location, R.SHEAR_RANGE).map(([e]) => e.id));
      if (kill) {
        if (now - s.hit >= R.ATTACK_GAP_TICKS) {
          const melee = R.bestMelee(slots(b));
          if (melee) toHotbar(b, melee.slot);
          b.lookAtEntity(sheep);
          if (b.attackEntity(sheep)) s.hits += 1;
          s.hit = now;
          s.last = { ...sheep.location };
        }
        return null;
      }
      const slot = slots(b).find((it) => it.typeId === "minecraft:shears");
      if (!slot) return ["failed", { outcome: "its shears are gone" }];
      toHotbar(b, slot.slot);
      b.lookAtEntity(sheep);
      const spot = sheep.location;
      // The game's own answer: true is this shear, never one a player made meanwhile.
      if (!b.interactWithEntity(sheep)) return ["failed", { outcome: "the game didn't shear it" }];
      s.shornAt = now;
      s.spot = spot;
      return null;
    },
  };
};

/** A real player by name: never the bot, which BDS lists among the players too. */
const playerNamed = (b, name) =>
  world.getAllPlayers().find((p) => p.id !== b.id && p.isValid !== false && p.name.toLowerCase() === name.toLowerCase());

const followTask = (q, b, tick) => {
  const first = playerNamed(b, q.player);
  // The name isn't echoed: it is player text, and the wrapper already knows which it sent.
  if (!first) return { fail: "that player isn't online" };
  if (first.dimension?.id !== b.dimension.id) return { fail: "that player isn't in the bot's dimension" };
  const id = first.id;
  const s = { nav: -Infinity, start: tick };
  return {
    kind: "follow",
    step(b, tick) {
      const p = world.getAllPlayers().find((x) => x.id === id && x.isValid !== false);
      const here = Boolean(p && p.dimension?.id === b.dimension.id);
      const d = here ? R.dist(b.location, p.location) : 0;
      const end = R.followStep({ here, d, elapsed: tick - s.start });
      if (end) return [end.status, { outcome: end.outcome, at: at(b) }];
      if (d > R.FOLLOW_NEAR) {
        if (tick - s.nav >= R.RENAV_TICKS) {
          chase(b, p);
          s.nav = tick;
        }
      } else if (s.nav > -Infinity) {
        b.stopMoving();
        s.nav = -Infinity;
      }
      return null;
    },
  };
};

// ---- the one running task -------------------------------------------------------------

const finish = (b, status, fields) => {
  const t = task;
  task = undefined;
  if (t.id) reply(t.id, status, { ...fields, obs: observe(b) });
  else reply(null, "reflex", { reflex: t.kind, result: status, ...fields });
  // A shooter it fought and couldn't reach (shade by its home, trial 69: shot dead twice
  // eating after the fight timed out) is one got away from: the routine holes up.
  if (!t.id && t.kind === "defend" && status !== "done" && R.SHOOTERS.has(fields?.mob)) shotAt = system.currentTick;
  // A creeper it couldn't finish (out of reach, a ledge, a wall): fled next, not struck
  // again and again while the routine waits on it.
  if (!t.id && t.kind === "strike" && status !== "done") reflexQuietUntil.strike = system.currentTick + R.REFLEX_QUIET_TICKS;
};

const interrupt = (b, why, extra = {}) => {
  if (!task) return;
  const t = task;
  b.stopMoving();
  t.cancel?.(b);
  task = undefined;
  const cut = t.cut?.(b) ?? {};
  if (t.id) reply(t.id, "failed", { why, ...extra, ...cut, obs: observe(b) });
};

/** Whether the bot is at the bottom of its hole with the cover on. */
const sealedIn = (b) => {
  if (!hole || hole.dim !== b.dimension.id) return false;
  const p = b.location;
  const { bottom, cover } = hole.plan;
  return Math.floor(p.x) === bottom.x && Math.floor(p.z) === bottom.z && R.feetY(p.y) === bottom.y && !R.passable(b.dimension.getBlock(cover)?.typeId);
};

/** Rock just over the bot's head (a mine, a cave, its hole): the few blocks above it,
 * not the column's top, which a forest's canopy or a house's roof would answer. */
const underground = (b) => {
  try {
    const p = b.location;
    const head = R.feetY(p.y) + 2;
    for (let dy = 0; dy < R.ROCK_ABOVE; dy++) {
      const id = b.dimension.getBlock({ x: Math.floor(p.x), y: head + dy, z: Math.floor(p.z) })?.typeId;
      if (R.isRock(id)) return true;
    }
  } catch {
    // An unloaded block reads as open sky: the fight rules as above ground.
  }
  return false;
};

const nearOwnBed = (b) => {
  const bed = R.homeOf(placedSpots(b), b.dimension.id)?.bed;
  // As fleeFrom measures it, so a flee that ends HOME_KEEP out is past it; and only at the
  // bed's level, as a blast down a mine under home can't reach it.
  const p = b.location;
  return Boolean(bed) && Math.abs(p.y - bed[1]) <= R.HOME_LEVEL && Math.hypot(p.x - bed[0] - 0.5, p.z - bed[2] - 0.5) < R.HOME_KEEP;
};

const reflexes = (b, tick) => {
  let creeper;
  try {
    [creeper] = b.dimension.getEntities({ type: "minecraft:creeper", location: b.location, maxDistance: R.CREEPER_NEAR, closest: 1 });
  } catch {
    creeper = undefined;
  }
  // A hit from a listed mob in the last 2 s. Its name and tamed state go through the attack
  // rules: one the bot may not attack is fled, never fought.
  let hurt;
  const by = lastHurt && tick - lastHurt.tick <= R.HURT_TICKS && alive(lastHurt.by) ? lastHurt.by : undefined;
  if (by) hurt = { type: by.typeId, d: R.dist(b.location, by.location), ok: !R.targetRefusal(facts(b, by)) };
  const h = hunger(b);
  if (h === undefined && !hungerUnread) {
    hungerUnread = true;
    // Console only, on purpose: it answers no verb, so the wrapper's store drops it and,
    // like every bot line, it never enters the event ring. The box check reads it from the
    // console log (`GET /minecraft/logs`, the home test's bot step 9).
    reply(null, "notice", { why: `hunger is unreadable (${HUNGER}): the eat reflex is off` });
  }
  const kind = R.reflex({
    hunger: h,
    hasFood: Boolean(R.bestFood(slots(b))),
    // Under its cover a creeper's blast mostly misses it, and a flee can't leave the
    // shaft: it would only cut the night short again and again.
    creeper: creeper && !sealedIn(b) ? R.dist(b.location, creeper.location) : undefined,
    running: task?.kind,
    hurt,
    health: healthOf(b),
    armed: Boolean(R.bestWeapon(slots(b))),
    melee: Boolean(R.bestMelee(slots(b))),
    sword: R.bestWeapon(slots(b))?.kind === "sword",
    // Read only with a creeper close: the record's a dynamic property.
    byBed: creeper && task?.kind !== "flee" && !task?.creeper ? nearOwnBed(b) : false,
    // Only read when something hurt it: three block reads every step otherwise.
    underground: Boolean(hurt) && underground(b),
    fightingCreeper: Boolean(task?.creeper),
    quiet: new Set(Object.keys(reflexQuietUntil).filter((k) => tick < reflexQuietUntil[k])),
  });
  // Shot from past sword reach (trial 69: a skeleton in the shade by its home killed it
  // twice as it stood eating, no reflex at all for one 3 or more off): the routine holes up.
  const shooter = hurt?.type.replace(/^minecraft:/, "");
  if (hurt && hurt.d > R.DEFEND_NEAR && R.SHOOTERS.has(shooter)) shotAt = tick;
  if (!kind) return;
  const mob = by?.typeId.replace(/^minecraft:/, "");
  const why = {
    eat: "hungry, eating",
    flee: "a creeper is close, getting away",
    strike: "a creeper is close, fighting it with a sword",
    defend: `a ${mob} hurt the bot, fighting back`,
    retreat: `a ${mob} hurt the bot, getting away`,
  }[kind];
  // A shooter got away from is still in bow range 8 off: the routine holes up out of its
  // arrows rather than walk back into them (obs.shot_at). Idle or busy, as a wait has no task.
  if (kind === "retreat" && R.SHOOTERS.has(mob)) shotAt = tick;
  interrupt(b, `interrupted: ${why}`, { reflex: kind });
  // Answered once: only a fresh hit starts another.
  if (kind === "defend" || kind === "retreat") lastHurt = undefined;
  const t = {
    eat: () => eatTask(b, tick),
    flee: () => fleeTask(b, creeper.location, tick),
    strike: () => strikeTask(b, creeper, tick),
    defend: () => fightTask(b, by, tick, "defend"),
    retreat: () => fleeTask(b, by.location, tick, "retreat"),
  }[kind]();
  if (t.fail) {
    // A reflex that can't run isn't tried again every step.
    reflexQuietUntil[kind] = tick + R.REFLEX_QUIET_TICKS;
    return;
  }
  task = { ...t, id: null, kind };
  reply(null, "reflex", { reflex: kind });
};

const scanStep = (b) => {
  const kind = R.NOTABLE_KINDS[scanAt % R.NOTABLE_KINDS.length];
  scanAt += 1;
  const box = R.scanBox(b.location);
  try {
    const ids = R.NOTABLE[kind].map(R.full);
    const hits = b.dimension.getBlocks(new BlockVolume(box.from, box.to), { includeTypes: ids }, true);
    const nearest = R.nearestOf(b.location, hits.getBlockLocationIterator());
    if (nearest) notable[kind] = nearest;
    else delete notable[kind];
  } catch {
    // An unloaded edge: the last answer for this kind stands until the next pass.
  }
};

const loadRoutine = () => {
  try {
    const st = JSON.parse(world.getDynamicProperty(ROUTINE) ?? "null");
    if (st && typeof st === "object") return { ...Routine.freshState(), ...st };
  } catch {
    // A record this build can't read starts the run's state over.
  }
  return Routine.freshState();
};

/** Sunk in powder snow: dug out of it, head first, and pushed up. Trial 48 (2027-01-01,
 * a new world's snowy slopes) walked into it twice and froze to death both times; the
 * pathfinder walks over it as ground. */
const thaw = (b) => {
  if (task && (task.kind === "strip_mine" || task.kind === "mine_to")) return;
  const p = b.location;
  const spots = [Math.floor(p.y + 1.6), Math.floor(p.y + 0.01)].map((y) => ({ x: Math.floor(p.x), y, z: Math.floor(p.z) }));
  let snow;
  try {
    snow = spots.find((l) => /powder_snow$/.test(b.dimension.getBlock(l)?.typeId ?? ""));
  } catch {
    return;
  }
  if (!snow) return;
  try {
    b.applyImpulse({ x: 0, y: R.SWIM_LIFT, z: 0 });
  } catch {
    b.jump();
  }
  // A player's powder snow (a trap by their base) is never dug: only pushed up out of.
  if (!protect.loaded || R.isProtected({ ...snow, dim: b.dimension.id }, protectedPoints(b))) return;
  const key = `${snow.x},${snow.y},${snow.z}`;
  if (thawing && thawing.key === key && system.currentTick - thawing.at < R.BREAK_MAX_TICKS) return;
  thawing = { key, at: system.currentTick };
  b.lookAtBlock?.(snow);
  b.breakBlock(snow);
};
let thawing;

/** Its head under water, whatever it's doing: pushed up each loop. Trial 37 (2027-01-01, a
 * new world) drowned twice at one lake, a walk ending in it. */
const surface = (b) => {
  const p = b.location;
  let block;
  try {
    block = b.dimension.getBlock({ x: Math.floor(p.x), y: Math.floor(p.y + 1.6), z: Math.floor(p.z) });
  } catch {
    return;
  }
  // Kelp, seagrass and anything waterlogged are water to breathe in, too. A push up, not
  // a jump: on the box a simulated player's jump() does nothing in water (it answers
  // false and sinks), and trial 38 (2027-01-01) drowned three times with it.
  if (!block || !(R.isWet(block.typeId) || block.isWaterlogged)) return;
  // Some builds refuse an impulse on a player: a jump then, rather than failing the
  // verb that is walking it out.
  try {
    b.applyImpulse({ x: 0, y: R.SWIM_LIFT, z: 0 });
  } catch {
    b.jump();
  }
  // Under a roof of ground with the water to its top: the roof dug through to breathe.
  // Trial 44 (2027-01-01) drowned in a pocket of water under a grass bank, pushed up
  // against it. Once a block at a time, so a dig started goes on.
  const roof = { x: Math.floor(p.x), y: Math.floor(p.y + 1.6) + 1, z: Math.floor(p.z) };
  const key = `${roof.x},${roof.y},${roof.z}`;
  if (breath && breath.key === key && system.currentTick - breath.at < R.BREAK_MAX_TICKS) return;
  let top;
  try {
    top = b.dimension.getBlock(roof);
  } catch {
    return;
  }
  // Only on a walk or idle: a mine's own break would be cut, and its tunnel roof dug into.
  // Never sand or gravel, nor under it, which would fall on its head; and only with the
  // protected points in hand, as a mine digs.
  if (task && task.kind !== "go_to") return;
  if (!top || !R.isEarth(top.typeId) || R.falls(top.typeId)) return;
  let over;
  try {
    over = b.dimension.getBlock({ ...roof, y: roof.y + 1 })?.typeId;
  } catch {
    return;
  }
  const spot = { ...roof, dim: b.dimension.id };
  if (R.falls(over ?? "") || !protect.loaded || !R.inWindow(protect.center, spot) || R.isProtected(spot, protectedPoints(b))) return;
  breath = { key, at: system.currentTick };
  b.lookAtBlock?.(roof);
  b.breakBlock(roof);
};
let breath;

const loop = () => {
  try {
    const b = live();
    if (!b) {
      if (task) {
        const t = task;
        task = undefined;
        if (t.id) reply(t.id, "failed", { why: "the bot is gone" });
      }
      // A body gone some other way (killed off, a reload) leaves no area loaded for it.
      if (area) dropArea();
      return;
    }
    if (died) return;
    const tick = system.currentTick;
    followArea(b);
    if (tick - leftAt >= LEFT_EVERY || tick < leftAt) sweepLeftovers();
    // By elapsed ticks: the loop runs every LOOP_TICKS from whatever tick the pack loaded
    // on, so a multiple of WEAR_EVERY might never come round after a reload.
    if (tick - wornAt >= WEAR_EVERY || tick < wornAt) {
      wornAt = tick;
      wearBest(b);
    }
    keepInventory(b);
    scanStep(b);
    reflexes(b, tick);
    surface(b);
    thaw(b);
    if (task) {
      const out = task.step(b, tick);
      // Unloaded reads counted in a row: a long walk crosses many areas as they load.
      task.unloaded = 0;
      if (out) {
        if (task.kind !== "place") b.stopMoving();
        finish(b, out[0], out[1]);
      }
    }
    // A run is a long walk's only: never into a mine's steps, a chase, or the next task,
    // and hunger goes several times faster at one.
    if (task?.kind !== "go_to" && b.isSprinting) {
      try {
        b.isSprinting = false;
      } catch {}
    }
  } catch (e) {
    // A read past the chunks loaded round the bot (trial 72: a walk to its new home's spot,
    // three in a row, each ended by one): the area catches up in a moment, so the task waits
    // for it a few seconds rather than fail.
    if (task && R.UNLOADED.test(String(e?.message ?? e)) && (task.unloaded = (task.unloaded ?? 0) + 1) <= R.UNLOADED_LOOPS) return;
    const t = task;
    task = undefined;
    const b = live();
    if (b) {
      try {
        b.stopMoving();
        b.stopBreakingBlock?.();
        t?.cancel?.(b);
      } catch {
        // The body went away mid-step: nothing left to stop.
      }
    }
    if (t?.id) reply(t.id, "failed", { why: String(e?.message ?? e).slice(0, 200) });
  } finally {
    system.runTimeout(loop, R.LOOP_TICKS);
  }
};
system.runTimeout(loop, R.LOOP_TICKS);

// ---- the ops --------------------------------------------------------------------------

// Bodies a reload left that couldn't be found yet: an id read back from an unloaded chunk
// is no entity, and forgotten, that body stood at the world's spawn for good (the box,
// 2026-12-31). Kept as [id, tick] and tried again at each spawn and every LEFT_EVERY
// ticks. Ids are handed out again after a server restart, so one kept from before it (the
// tick it was kept at is past the restarted clock) is dropped, never taken away.
const BOT_LEFT = "jb:bot:left";
// The tick the recorded body spawned at, for telling this session's from a past one's.
const BOT_ID_AT = "jb:bot:id:at";
const LEFT_EVERY = 200;
const LEFT_MAX = 4;
let leftAt = 0;

const readLeft = () => {
  let left;
  try {
    left = JSON.parse(String(world.getDynamicProperty(BOT_LEFT) ?? "[]"));
  } catch {
    return [];
  }
  if (!Array.isArray(left)) return [];
  const now = system.currentTick;
  return left.filter((e) => Array.isArray(e) && typeof e[0] === "string" && Number.isFinite(e[1]) && e[1] <= now);
};

const takeAway = (id) => {
  // Never the body it has now, whatever the record says.
  if (id === bot?.id || id === world.getDynamicProperty(BOT_ID)) return false;
  try {
    const old = world.getEntity?.(id);
    if (!old || old.typeId !== "minecraft:player") return false;
    // A SimulatedPlayer handle has disconnect; one read back has remove (a real player's
    // throws).
    if (typeof old.disconnect === "function") old.disconnect();
    else old.remove();
  } catch {
    return false;
  }
  return true;
};

/** Takes away the bodies left behind that can be found now: the ids taken, oldest first. */
const sweepLeftovers = () => {
  leftAt = system.currentTick;
  const left = readLeft();
  const taken = left.filter(([id]) => takeAway(id)).map(([id]) => id);
  const kept = left.filter(([id]) => !taken.includes(id));
  world.setDynamicProperty(BOT_LEFT, kept.length ? JSON.stringify(kept) : undefined);
  return taken;
};

const removeLeftover = () => {
  const id = world.getDynamicProperty(BOT_ID);
  const since = world.getDynamicProperty(BOT_ID_AT);
  world.setDynamicProperty(BOT_ID, undefined);
  world.setDynamicProperty(BOT_ID_AT, undefined);
  // Kept only from this session: a body from before a restart is gone, and its id may be
  // another's now.
  if (typeof id === "string" && Number.isFinite(since) && since <= system.currentTick) {
    const left = readLeft().filter(([l]) => l !== id);
    world.setDynamicProperty(BOT_LEFT, JSON.stringify([...left, [id, system.currentTick]].slice(-LEFT_MAX)));
  }
  const taken = sweepLeftovers();
  return taken.includes(id) ? id : taken[0];
};

/** Where the bot stands by its own newest bed (the home the routine keeps), or undefined. */
const bedSpot = (dimension) => {
  const home = R.homeOf(placedSpots({ dimension }), dimension.id);
  return home ? { x: home.bed[0] + 0.5, y: home.bed[1] + 1, z: home.bed[2] + 0.5 } : undefined;
};

/** Its respawn point by its bed: whether the game took it. */
const setBedSpawn = (b, at) => {
  try {
    b.setSpawnPoint({ x: Math.floor(at.x), y: Math.floor(at.y), z: Math.floor(at.z), dimension: b.dimension });
    return true;
  } catch {
    return false;
  }
};

const spawnPoint = (at, dimension) => {
  if (at) return at;
  const s = world.getDefaultSpawnLocation();
  // Bedrock reports an unset spawn height as 32767, and a new world's as 320, the build
  // limit (the box, 2027-01-01: spawned there, it fell and died): the ground there instead.
  return onGround(s, dimension);
};

/** Two ticks on, once its own chunk is loaded: set down on the ground if it stands high
 * over it. The column under a spawn point can read wrong before anything is there (the
 * box, 2027-01-01: a new world's spawn went in at y 320 and the bot fell to its death). */
const setDownSoon = (tries = R.SET_DOWN_TRIES, wait = 2) =>
  system.runTimeout(() => {
    const me = live();
    // A death in the window ends the chain: the respawn starts its own.
    if (!me || died) return;
    // One read: the game's location is a new object each time it's read.
    const here = me.location;
    const top = topOf(here, me.dimension);
    let to = onGround(here, me.dimension, top);
    // In a cave far under the column's top: the y 64 guess for a spawn whose height the game
    // keeps unset, as the game puts a player on the ground. Trial 73 (2027-01-02) came in
    // in a dripstone cave 30 under a mountain, and died there four times by day.
    // Never off its own bed (a roof or a canopy grown over it), nor out of the overworld.
    const bed = bedSpot(me.dimension);
    const byBed = bed && Math.hypot(here.x - bed.x, here.z - bed.z) <= R.SPAWN_BED_NEAR && Math.abs(here.y - bed.y) <= R.SPAWN_BED_NEAR;
    const over = me.dimension.id === "minecraft:overworld";
    if (to === here && over && !byBed && top && top.location.y + 1 - here.y >= R.SPAWN_CAVE_DEPTH) to = { x: here.x, y: top.location.y + 1, z: here.z };
    if (to !== here) me.teleport(to);
    // Its column still unread: looked at again, as a body guessed into the ground at y 64
    // suffocates there before anything else moves it (trial 40).
    else if (!top && tries > 1) setDownSoon(tries - 1, R.SET_DOWN_GAP);
  }, wait);

/** `at`, or the ground under it when it stands well over the column's top block. */
const topOf = (at, dimension) => {
  let top;
  try {
    top = dimension.getTopmostBlock?.({ x: at.x, z: at.z });
  } catch {
    top = undefined;
  }
  // A top at the build limit is a column not yet read, as no top at all is.
  return top && top.location.y < 300 ? top : undefined;
};

const onGround = (at, dimension, top = topOf(at, dimension)) => {
  if (top && at.y > top.location.y + R.FALL_SAFE) return { x: at.x, y: top.location.y + 1, z: at.z };
  if (!top && at.y > 300) return { x: at.x, y: 64, z: at.z };
  // Set in solid ground, under the top: up onto it. Trial 40 (2027-01-01, a new world)
  // went in at y 64, the guess for a column not yet read, inside a hill, and suffocated
  // four times there.
  if (top && at.y < top.location.y + 1 && inGround(at, dimension)) return { x: at.x, y: top.location.y + 1, z: at.z };
  return at;
};

// Feet and head both: a body on a slab or its bed has its feet in that block, and under a
// roof or a tree that must not read as buried.
const inGround = (at, dimension) =>
  [0, 1].every((dy) => {
    try {
      const b = dimension.getBlock({ x: Math.floor(at.x), y: Math.floor(at.y + 0.01) + dy, z: Math.floor(at.z) });
      return Boolean(b) && !R.passable(b.typeId);
    } catch {
      return false;
    }
  });

// Verbs that plan from the block under the bot's middle.
const FOOTED = new Set(["go_to", "collect", "strip_mine", "mine_to", "hole_up", "home_wall"]);

/** The middle of the block that holds the bot up when its own middle is over open air,
 * else null. Trial 53 (2027-01-01, a new world) stood on the corner of a grass block at a
 * ravine's edge: every walk read the air under its middle as a drop, and every hole as no
 * ground to dig, and it stopped there. */
const perch = (b) => {
  if (b.isOnGround === false) return null;
  const p = b.location;
  const y = R.feetY(p.y);
  const held = (x, z) => {
    try {
      const d = b.dimension;
      const under = d.getBlock({ x, y: y - 1, z })?.typeId;
      return Boolean(under) && !R.passable(under) && !R.isHazard(under) && [0, 1].every((dy) => R.passable(d.getBlock({ x, y: y + dy, z })?.typeId ?? "minecraft:stone"));
    } catch {
      return false;
    }
  };
  const fx = Math.floor(p.x);
  const fz = Math.floor(p.z);
  // Only its middle truly over open air: on a slab, farmland, a path, a bed or in a gate
  // its feet are in the block it stands on, and it stands fine.
  const open = (dy) => R.passable(b.dimension.getBlock({ x: fx, y: y + dy, z: fz })?.typeId ?? "minecraft:stone");
  try {
    if (!open(-1) || !open(0)) return null;
  } catch {
    return null;
  }
  // The blocks under its hitbox's corners (the body is 0.6 wide).
  for (const [dx, dz] of [[-0.3, -0.3], [0.3, -0.3], [-0.3, 0.3], [0.3, 0.3]]) {
    const x = Math.floor(p.x + dx);
    const z = Math.floor(p.z + dz);
    if ((x !== fx || z !== fz) && held(x, z)) return { x: x + 0.5, y: p.y, z: z + 0.5 };
  }
  return null;
};

// Starting a task: a refusal or failure answers at once; a task answers `running` now
// and its outcome later, from the loop.
const start = (q, made) => {
  if (made.refuse) return reply(q.id, "refused", { why: made.refuse, ...made.extra });
  if (made.fail) return reply(q.id, "failed", { why: made.fail, ...made.extra });
  task = { ...made, id: q.id };
  reply(q.id, "running", { verb: q.op });
};

const verbs = {
  go_to: (q, b, tick) => start(q, goToTask(q, b, tick)),
  collect: (q, b, tick) => start(q, collectTask(q, b, tick)),
  strip_mine: (q, b, tick) => start(q, stripMineTask(q, b, tick)),
  mine_to: (q, b, tick) => start(q, mineToTask(q, b, tick)),
  leave_mine: (q, b, tick) => start(q, leaveMineTask(b, tick)),
  recover: (q, b, tick) => start(q, recoverTask(b, tick)),
  hole_up: (q, b, tick) => start(q, holeUpTask(b, tick)),
  home_wall: (q, b, tick) => start(q, homeWallTask(q, b, tick)),
  place: (q, b) => start(q, placeTask(q, b)),
  eat: (q, b, tick) => start(q, eatTask(b, tick)),
  smelt: (q, b, tick) => start(q, smeltTask(q, b, tick)),
  sleep: (q, b, tick) => start(q, sleepTask(b, tick)),
  shear: (q, b, tick) => start(q, shearTask(b, tick)),
  deposit(q, b) {
    const [status, fields] = deposit(q, b);
    reply(q.id, status, { ...fields, obs: observe(b) });
  },
  withdraw(q, b) {
    const [status, fields] = withdraw(q, b);
    reply(q.id, status, { ...fields, obs: observe(b) });
  },
  attack: (q, b, tick) => start(q, attackTask(q, b, tick)),
  follow: (q, b, tick) => start(q, followTask(q, b, tick)),
  craft(q, b) {
    const [status, fields] = craft(q, b);
    reply(q.id, status, { ...fields, obs: observe(b) });
  },
  say(q, b, tick) {
    if (!R.sayAllowed(lastSay, tick)) return reply(q.id, "failed", { why: "the bot said something less than 10 s ago" });
    lastSay = tick;
    b.chat(q.text);
    reply(q.id, "done", { said: q.text });
  },
  respawn(q, b) {
    if (!died) return reply(q.id, "failed", { why: "the bot isn't dead" });
    const where = died;
    // Read before the body leaves, while the spot is still loaded: what lies there now of
    // the kinds it had, as it fell (the game drops it a tick on, not in the death event).
    const lost = lostKit && lostKit.dim === b.dimension.id ? itemsNear(b, where, R.DEATH_DROP_REACH).filter(([, t]) => lostKit.kinds.has(t)) : [];
    drops = lost.length ? { ids: new Set(lost.map(([e]) => e.id)), at: where, dim: b.dimension.id, way: lostKit.way } : undefined;
    lostKit = undefined;
    b.respawn();
    died = undefined;
    // With no bed the game puts it back at the world's spawn, which a new world keeps at
    // the build limit: set down on the ground below before the fall kills it again.
    setDownSoon();
    // Back at its bed: a way out of where it died leads nowhere.
    wayOut = undefined;
    hole = undefined;
    const restored = restoreInventory(b);
    reply(q.id, "done", { died_at: where, restored, drops: lost.length, obs: observe(b) });
  },
};

// ---- look (§B3) -------------------------------------------------------------------------
// The one look being read: a few layers a tick, beside whatever verb is running.
let looking;

const lookStep = () => {
  const l = looking;
  if (!l) return;
  try {
    const b = live();
    if (!b) {
      looking = undefined;
      return reply(l.q.id, "failed", { why: "no bot" });
    }
    const [x0, y0, z0] = l.box.o;
    const [sx, sy, sz] = l.box.s;
    const total = sx * sy * sz;
    const end = Math.min(total, l.ids.length + R.LOOK_READS_PER_TICK);
    for (let i = l.ids.length; i < end; i++) {
      const x = x0 + (i % sx);
      const z = z0 + (Math.floor(i / sx) % sz);
      const y = y0 + Math.floor(i / (sx * sz));
      let id;
      try {
        id = b.dimension.getBlock({ x, y, z })?.typeId;
      } catch {
        // Unloaded or past the build height: drawn as air.
      }
      l.ids.push(String(id ?? "minecraft:air").replace(/^minecraft:/, ""));
    }
    if (l.ids.length < total) return system.runTimeout(lookStep, 1);
    looking = undefined;
    sendView(b, l);
  } catch (e) {
    looking = undefined;
    reply(l.q.id, "failed", { why: String(e?.message ?? e).slice(0, 200) });
  }
};

// What is in the box besides blocks, by kind and place only: never a name or a name tag.
const inBox = (box, p) =>
  [0, 1, 2].every((k) => {
    const v = Math.floor([p.x, p.y, p.z][k]);
    return v >= box.o[k] && v < box.o[k] + box.s[k];
  });
const viewEntities = (b, box) => {
  const out = [];
  const round = (p) => ({ x: Math.round(p.x * 10) / 10, y: Math.round(p.y * 10) / 10, z: Math.round(p.z * 10) / 10 });
  for (const e of b.dimension.getEntities({ location: b.location, maxDistance: 64 })) {
    if (out.length >= R.VIEW_ENTITIES_MAX) break;
    if (e.id === b.id || ["minecraft:item", "minecraft:xp_orb", "minecraft:player"].includes(e.typeId)) continue;
    if (inBox(box, e.location)) out.push({ k: e.typeId.replace(/^minecraft:/, ""), ...round(e.location) });
  }
  for (const p of world.getAllPlayers()) {
    if (out.length >= R.VIEW_ENTITIES_MAX) break;
    if (p.id !== b.id && p.dimension?.id === b.dimension.id && inBox(box, p.location)) out.push({ k: "player", ...round(p.location) });
  }
  return out;
};

const sendView = (b, l) => {
  const { p, r } = R.encodeRuns(l.ids);
  const d = b.getViewDirection();
  const at = b.location;
  const view = {
    o: l.box.o,
    s: l.box.s,
    p,
    r,
    bot: { x: at.x, y: at.y, z: at.z, d: [d.x, d.y, d.z] },
    ents: viewEntities(b, l.box),
    t: world.getTimeOfDay(),
  };
  const parts = R.viewParts(JSON.stringify(view));
  if (!parts) return reply(l.q.id, "refused", { why: "too varied: a smaller look fits" });
  parts.forEach((data, part) => emit({ ev: "view", id: l.q.id, part, of: parts.length, data }));
  reply(l.q.id, "done", { count: parts.length });
};

const ops = {
  look(q) {
    const b = live();
    if (!b) return reply(q.id, "failed", { why: "no bot" });
    if (looking) return reply(q.id, "refused", { why: "a look is already being read" });
    looking = { q, box: R.lookBox(b.location, b.getViewDirection(), q), ids: [] };
    reply(q.id, "running", { verb: "look" });
    system.runTimeout(lookStep, 1);
  },
  spawn(q) {
    if (live()) return reply(q.id, "failed", { why: "already spawned" });
    // A script /reload drops the handle but may leave the old body standing: found by
    // its recorded id, it is taken away before a second JB-Bot appears.
    const left = removeLeftover();
    const dimension = world.getDimension("minecraft:overworld");
    // By its bed, as a player whose bed it is would come back: the game keeps a spawn point
    // only as long as the body, so after a restart the next one came back at the world's
    // spawn, and on the box (2026-12-31) died twice walking 300 blocks home empty-handed.
    // A spot asked for (back where a pack push took it) still respawns by the bed.
    const bed = bedSpot(dimension);
    let where = spawnPoint(q.at ?? bed, dimension);
    try {
      bot = spawnSimulatedPlayer({ dimension, ...where }, R.BOT_NAME, GameMode.Survival);
    } catch (e) {
      // Its bed's ground not loaded: the world's spawn, as before.
      if (q.at || !bed) throw e;
      where = spawnPoint(undefined, dimension);
      bot = spawnSimulatedPlayer({ dimension, ...where }, R.BOT_NAME, GameMode.Survival);
    }
    const spawn = bed ? setBedSpawn(bot, bed) : undefined;
    world.setDynamicProperty(BOT_ID, bot.id);
    world.setDynamicProperty(BOT_ID_AT, system.currentTick);
    died = undefined;
    // The stable jbrain pack skips this body by its id (its welcome, Tricorder, death
    // and spawn-point hooks). Dynamic properties are per pack, so it can't read ours.
    system.sendScriptEvent?.("jb:botbody", JSON.stringify({ entity: bot.id }));
    const restored = restoreInventory(bot);
    // A last body's areas may be left (a reload, a crash): cleared now, and the new one
    // added a tick on, as the game won't add a name it removes in the same tick.
    area = undefined;
    dropArea(bot);
    areaRetryAt = system.currentTick + 1;
    wayOut = undefined;
    hole = undefined;
    // By the bed or, its ground unloaded, at the world's spawn: checked either way, as a
    // body on the ground is never moved.
    if (!q.at) setDownSoon();
    const fields = { entity: bot.id, at: where, restored };
    if (spawn !== undefined) fields.spawn = spawn;
    if (left) fields.removed = left;
    reply(q.id, "done", fields);
  },
  despawn(q) {
    const b = live();
    if (b && task) interrupt(b, "the bot was despawned");
    task = undefined;
    if (b && !died) keepInventory(b);
    dropArea(b);
    world.setDynamicProperty(BOT_ID, undefined);
    world.setDynamicProperty(BOT_ID_AT, undefined);
    bot = undefined;
    died = undefined;
    if (!b) return reply(q.id, "failed", { why: "no bot" });
    b.disconnect();
    reply(q.id, "done");
  },
  observe(q) {
    const b = live();
    if (!b) return reply(q.id, "failed", { why: "no bot" });
    reply(q.id, "done", { entity: b.id, dead: Boolean(died), running: task ? (task.id ?? task.kind) : null, obs: observe(b) });
  },
  // The routine's next step (routine.js): first what the last one's answer taught it,
  // then a decision from the body as it is now. `blip`: why the backend got no answer to
  // that step from the pack (the sidecar didn't answer), when it got none.
  plan(q) {
    const b = live();
    if (!b) {
      // A push of new scripts reloads the pack, and the body goes with it: back where it
      // stood, its things restored, and the run carries on. Once a load, and only for a
      // body lost to one: a despawn or a body that won't spawn there stops the run.
      const st = q.fresh ? undefined : loadRoutine();
      if (!st?.last_at || st.load === LOAD || q.winding_down) return reply(q.id, "failed", { why: "no bot" });
      st.load = LOAD;
      st.pending = null;
      world.setDynamicProperty(ROUTINE, JSON.stringify(st));
      return reply(q.id, "done", { step: { verb: "spawn", args: { at: st.last_at }, why: "the pack reloaded" } });
    }
    // A fresh run forgets all but its home: a bed blown up since the last run left an
    // older one far off as the record's newest, and trial 11 (2026-12-31) walked 300
    // blocks to it at night.
    const st = q.fresh ? { ...Routine.freshState(), home: loadRoutine().home ?? null } : loadRoutine();
    st.last_at = { x: Math.floor(b.location.x) + 0.5, y: Math.floor(b.location.y + 0.01), z: Math.floor(b.location.z) + 0.5 };
    const p = st.pending;
    if (p) {
      const sent = sentBy.get(p.step.verb) ?? 0;
      const sentSince = p.load === LOAD && sent > p.seq;
      const final = finalBy.get(p.step.verb);
      const answered = sentSince && final?.seq === sent;
      if (answered) Routine.learn(p.step, final.answer, st);
      // Sent and never answered, or the backend says it failed short of the pack (the
      // wrapper refused it, the sidecar didn't answer): that failure.
      else if (sentSince || q.blip) Routine.learn(p.step, { status: q.refused ? "refused" : "failed", why: q.blip || "no answer from the pack" }, st);
      // A reload since: whatever the step did, its answer is gone.
      else if (p.load !== LOAD) Routine.learn(p.step, { status: "failed", why: "the pack reloaded" }, st);
      else {
        // Never sent (this plan's answer to the last one was lost): the same step again.
        st.load = LOAD;
        world.setDynamicProperty(ROUTINE, JSON.stringify(st));
        return reply(q.id, "done", { step: { verb: p.step.verb, args: p.step.args, why: p.step.why }, tally: Routine.tally(st) });
      }
      st.pending = null;
    }
    st.load = LOAD;
    let next;
    if (st.fails >= Routine.FAILS_MAX) next = Routine.step("stop", {}, { why: `${st.last_verb} failed ${st.fails} times: ${st.fail_why}` });
    else if (st.pause) {
      st.pause = false;
      next = Routine.step("wait", {}, { why: `a moment after ${st.last_verb}` });
    } else {
      const obs = { ...observe(b), dead: Boolean(died), running: task ? (task.id ?? task.kind) : null, shot_at: shotAt !== undefined && system.currentTick - shotAt <= R.SHOT_FRESH_TICKS ? shotAt : null };
      // No home yet and a bed to make one: where on open ground, found once (the routine
      // keeps it).
      // Not while busy, dead or underground, where the routine doesn't settle.
      const settling = !obs.home && !st.settle && !obs.running && !died && !st.leave && !st.in_hole;
      if (settling && Object.keys(obs.inv ?? {}).some(R.isHomeBed)) obs.home_spot = homeSpotNear(b);
      next = Routine.decide(obs, st, q.winding_down);
      // Where a walk began, for what it gained if it fails (Routine.learn).
      if (next.verb === "go_to" && obs.pos) next.from = { x: obs.pos.x, y: obs.pos.y, z: obs.pos.z };
      // A wait is the routine choosing to stay: walks around it (home after a flee)
      // aren't a back-and-forth.
      if (next.verb === "wait") st.walks = 0;
      else if (next.verb !== "stop") st.pending = { step: next, seq: sentSeq, load: LOAD };
    }
    world.setDynamicProperty(ROUTINE, JSON.stringify(st));
    reply(q.id, "done", { step: { verb: next.verb, args: next.args, why: next.why }, tally: Routine.tally(st) });
  },
  stop(q) {
    const b = live();
    const was = task ? (task.id ?? task.kind) : null;
    if (b) interrupt(b, "stopped");
    task = undefined;
    reply(q.id, "done", { stopped: was });
  },
  protect(q) {
    // A new set is being sent: until its last chunk lands, nothing is protected for sure,
    // so collect and place wait.
    if (q.mode === "replace") {
      protect.loaded = false;
      protect.pendingCenter = q.center;
    }
    protect.pending = q.mode === "replace" ? [...q.points] : [...protect.pending, ...q.points];
    if (protect.pending.length > R.PROTECT_MAX) {
      protect.pending = [];
      return reply(q.id, "refused", { why: `more than ${R.PROTECT_MAX} protected points` });
    }
    if (q.done) {
      protect.points = protect.pending;
      protect.center = protect.pendingCenter;
      protect.loaded = true;
      protect.loadedAt = system.currentTick;
    }
    reply(q.id, "done", { protected: protect.pending.length, loaded: protect.loaded });
  },
};

world.afterEvents.entityDie.subscribe((ev) => {
  try {
    task?.onDeath?.(ev.deadEntity?.id);
  } catch {
    // A dead entity's id read can throw; then the fight reads the handle instead.
  }
  const b = bot;
  if (!b || ev.deadEntity?.id !== b.id || ev.deadEntity.id !== world.getDynamicProperty(BOT_ID)) return;
  const { x, y, z } = b.location;
  died = { x, y, z };
  const kept = Boolean(world.gameRules?.keepInventory);
  const kinds = new Set(R.unpackInventory(world.getDynamicProperty(BOT_INV) ?? "[]").map((s) => s.typeId));
  // The game dropped everything where it died (unless keepInventory is on, when the body
  // keeps it): giving it all back on respawn as well would duplicate it.
  if (!kept) world.setDynamicProperty(BOT_INV, undefined);
  let way;
  if (task) {
    const t = task;
    task = undefined;
    try {
      // A dig cut by the death keeps its way out, as for a reflex: the way back in too.
      // Only this cut's: an older mine's, left by a leave_mine that got stuck, would send
      // recover down a stair to drops lying elsewhere.
      wayOut = undefined;
      t.cut?.(b);
      way = wayOut?.spots;
    } catch {
      // A dead body's reads can throw: then there's no way in, only a walk.
    }
    if (t.id) reply(t.id, "failed", { why: "the bot died", died_at: died });
  }
  lostKit = kept || !kinds.size ? undefined : { kinds, way, dim: b.dimension.id };
  reply(null, "died", { at: died, cause: ev.damageSource?.cause ?? null });
});

// The defend reflex's input: who last hurt the bot. Filtered by id here rather than with
// the event's entity filter, which would hold a handle that a respawn or reload replaces.
world.afterEvents.entityHurt?.subscribe((ev) => {
  const b = bot;
  if (!b || ev.hurtEntity?.id !== b.id) return;
  const by = ev.damageSource?.damagingEntity;
  if (by && by.id !== b.id) lastHurt = { tick: system.currentTick, by };
});

// A block of the bot's that a player broke, or a blast took, is off the record at once:
// a player could otherwise put their own furnace or chest on the spot between two reads.
const unrecord = (dim, locs) => {
  let mine = R.parsePlaced(world.getDynamicProperty(BOT_PLACED));
  const before = mine.length;
  for (const l of locs) mine = R.withoutSpot(mine, { x: l.x, y: l.y, z: l.z }, dim);
  if (mine.length !== before) savePlaced(mine);
};
world.afterEvents.playerBreakBlock?.subscribe((ev) => {
  try {
    unrecord(ev.dimension?.id ?? ev.block.dimension.id, [ev.block.location]);
  } catch {
    // A break this pack can't read leaves the lazy check on the next read.
  }
});
world.afterEvents.explosion?.subscribe((ev) => {
  try {
    unrecord(ev.dimension.id, ev.getImpactedBlocks().map((bl) => bl.location));
  } catch {
    // As above.
  }
});

system.afterEvents.scriptEventReceive.subscribe((ev) => {
  if (ev.id !== "jb:bot") return;
  if (!R.fromServer(ev, ScriptEventSource)) {
    // No id echoed: a forged source mustn't be able to answer a request it didn't make.
    return reply(null, "refused", { why: "only the server console drives the bot" });
  }
  let q;
  try {
    q = R.parseBot(ev.message);
  } catch (e) {
    return reply(R.idOf(ev.message), "refused", { why: String(e.message ?? e) });
  }
  if (R.VERBS.has(q.op)) {
    sentSeq += 1;
    sentBy.set(q.op, sentSeq);
    issued.set(q.id, { op: q.op, seq: sentSeq });
    if (issued.size > ISSUED_MAX) issued.delete(issued.keys().next().value);
  }
  try {
    if (ops[q.op]) return ops[q.op](q);
    const b = live();
    if (!b) return reply(q.id, "failed", { why: "no bot" });
    if (died && q.op !== "respawn") return reply(q.id, "failed", { why: "the bot is dead: respawn it first" });
    // One verb at a time: a new one waits for `stop`, never cuts in.
    if (task) return reply(q.id, "failed", { why: `busy with ${task.id ?? task.kind}` });
    if (FOOTED.has(q.op)) {
      const on = perch(b);
      if (on) b.teleport(on);
    }
    verbs[q.op](q, b, system.currentTick);
  } catch (e) {
    reply(q.id, "failed", { why: String(e?.message ?? e).slice(0, 200) });
  }
});
