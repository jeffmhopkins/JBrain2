// The bot's body (docs/plans/MINECRAFT_BOT_PLAN.md §B0, §B1a): one Mojang SimulatedPlayer,
// driven by `scriptevent jb:bot {json}` from the server console and answering with one
// `[jbrain] {"ev":"bot",…}` line per outcome. Beta script modules, so this pack goes
// only into a test world with Beta APIs on; the stable jbrain pack never depends on it.
// The rules are in bot_rules.js; this file only drives the game with them.
import { BlockVolume, Direction, GameMode, ItemStack, ScriptEventSource, system, world } from "@minecraft/server";
import { spawnSimulatedPlayer } from "@minecraft/server-gametest";
import * as R from "./bot_rules.js";

// Every line goes through JSON.stringify, so no text reaches the console unescaped.
const emit = (ev) => console.log(`[jbrain] ${JSON.stringify(ev)}`);
const reply = (id, status, fields) => emit(R.botLine(id, status, fields));

// The bot is known by its entity id, never its name or a tag, which an operator could
// copy with /tag or a renamed player. The id outlives a script reload; the handle doesn't.
const BOT_ID = "jb:bot:id";
// Its inventory, kept across a despawn and a death (B0 saw a fresh body come back empty).
const BOT_INV = "jb:bot:inv";
// The spots it placed blocks at: the only doors, chests and the like it may use.
const BOT_PLACED = "jb:bot:placed";
const PLACED_MAX = 64;

let bot;
let task;
let died;
let area;
let lastSay;
let scanAt = 0;
const notable = {};
const recentBreaks = [];
// Protected points (§B1 "No griefing"), sent by the backend before each collect. Kept in
// memory only: after a reload collect waits for the next send rather than trusting a copy.
// `center` is the spot the loaded set was sent for; outside its window it says nothing.
const protect = { points: [], pending: [], loaded: false, center: null, pendingCenter: null };
let reflexQuietUntil = 0;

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

const nearby = (b) => {
  const pos = b.location;
  const mobs = [];
  for (const e of b.dimension.getEntities({ location: pos, maxDistance: R.MOB_RANGE })) {
    if (["minecraft:item", "minecraft:xp_orb", "minecraft:player"].includes(e.typeId) || e.id === b.id) continue;
    mobs.push({ typeId: e.typeId, d: R.dist(pos, e.location), nameTag: e.nameTag });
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
    blocks: notable,
    ...nearby(b),
  });
};

const at = (b) => {
  const { x, y, z } = b.location;
  return { x, y, z };
};

// ---- the kept inventory and the ticking area ------------------------------------------

const keepInventory = (b) => {
  const packed = R.packInventory(slots(b));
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
        inv.setItem(s.slot, new ItemStack(s.typeId, s.amount));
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

const followArea = (b) => {
  const pos = { ...b.location, dim: b.dimension.id };
  if (!R.areaNeedsMove(area, pos)) return;
  command(b.dimension, R.areaRemove());
  if (command(b.dimension, R.areaAdd(pos))) area = pos;
};

const dropArea = (b) => {
  if (b) command(b.dimension, R.areaRemove());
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
  return R.standingY(top.location.y, idAt);
};

/** A trip as hops of at most HOP_MAX blocks: each hop's height is found, and a partial or
 * stalled hop is tried again bent to each side (DETOUR_TURNS), then shorter. A hop that
 * failed every heading at `tries` lengths is stuck. */
const walker = (target, arrived, tries = R.HOP_TRIES, turns = R.DETOUR_TURNS) => {
  const s = { len: R.HOP_MAX, tries: 0, turn: 0, hop: null, last: false };
  const fail = (b) => {
    b.stopMoving();
    s.hop = null;
    // The hop onto the target's own column isn't bent: a detour from a block or two short
    // "arrives" at once and would start the straight try over, until the deadline.
    s.turn = s.last ? turns.length : s.turn + 1;
    if (s.turn < turns.length) return null;
    s.turn = 0;
    s.tries += 1;
    s.len = R.shorter(s.len);
    return s.tries >= tries ? "stuck" : null;
  };
  return (b, tick) => {
    const pos = b.location;
    if (arrived(pos)) return "arrived";
    if (!s.hop) {
      const col = R.hopToward(pos, target, s.len, turns[s.turn]);
      const last = col.x === target.x && col.z === target.z;
      const y = last && target.y !== undefined ? target.y : (standAt(b.dimension, col) ?? pos.y);
      const to = { x: col.x, y, z: col.z };
      s.last = last;
      const nav = b.navigateToLocation(to);
      // B0: a partial path leaves the bot standing still, so it counts as a failed hop.
      if (!nav?.isFullPath) return fail(b);
      s.hop = R.walkStart(to, pos, tick);
      s.last = last;
      return null;
    }
    const { walk, outcome } = R.walkStep(s.hop, pos, tick);
    s.hop = walk;
    if (outcome === "arrived") {
      if (arrived(pos)) return "arrived";
      // At the target's own column and still short of the goal (a block out of reach
      // from there): another hop would be zero blocks long, so it is a failed try.
      if (s.last) return fail(b);
      Object.assign(s, { hop: null, tries: 0, turn: 0, len: R.HOP_MAX });
      return null;
    }
    return outcome === "stuck" ? fail(b) : null;
  };
};

const goToTask = (q, b, tick) => {
  const target = q.to;
  const deadline = tick + R.goToTicks(b.location, target);
  const step = walker(target, (pos) => R.dist(pos, target) <= R.ARRIVE_BLOCKS);
  return {
    kind: "go_to",
    step(b, tick) {
      if (tick >= deadline) return ["failed", { outcome: "timeout", at: at(b) }];
      const r = step(b, tick);
      if (r === "arrived") return ["done", { outcome: "arrived", at: at(b) }];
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
    const from = { x: Math.floor(origin.x) - r, y: Math.floor(origin.y) - 16, z: Math.floor(origin.z) - r };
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
      // and a detour beside a block a few steps off is no way to reach it.
      walk: walker(stand, (p) => R.dist(p, center) <= R.REACH + 0.5, 1, [0]),
    });
    return null;
  };
  const steps = {
    find,
    walk(b, tick) {
      const r = s.walk(b, tick);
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
        recentBreaks.push({ loc: { ...s.target }, tick });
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
  const inv = inventory(b);
  for (const [id, n] of plan.take) {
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
  }
  const [item, n] = plan.give;
  const rest = inv.addItem(new ItemStack(R.full(item), n));
  if (rest) b.dimension.spawnItem(rest, b.location);
  return ["done", { item, made: n, crafts: plan.crafts }];
};

const placedSpots = () => {
  try {
    const v = JSON.parse(world.getDynamicProperty(BOT_PLACED) ?? "[]");
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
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
  const mine = placedSpots().some((p) => p[0] === below.x && p[1] === below.y && p[2] === below.z);
  const touch = R.touchRefusal(b.dimension.getBlock(below)?.typeId, mine);
  return touch ? { fail: touch } : null;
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
  let spot;
  let below;
  for (const s of where.spots) {
    const why = placeCheck(b, s);
    if (!why) {
      spot = s;
      below = { x: s.x, y: s.y - 1, z: s.z };
      break;
    }
    first ??= why;
  }
  if (!spot) return first;
  toHotbar(b, slot.slot);
  const used = b.useItemInSlotOnBlock(b.selectedSlotIndex, below, Direction.Up);
  let waited = false;
  return {
    kind: "place",
    step(b) {
      if (!waited) {
        waited = true;
        return null;
      }
      const got = b.dimension.getBlock(spot)?.typeId;
      if (R.isOpen(got)) return ["failed", { why: used ? "the game didn't place it" : "the game refused the placement", at: spot }];
      world.setDynamicProperty(BOT_PLACED, JSON.stringify([...placedSpots(), [spot.x, spot.y, spot.z]].slice(-PLACED_MAX)));
      return ["done", { placed: got.replace(/^minecraft:/, ""), at: spot }];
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

const fleeTask = (b, creeper, tick) => {
  const target = R.fleeFrom(b.location, creeper);
  const step = walker(target, (pos) => R.dist(pos, target) <= R.ARRIVE_BLOCKS);
  const until = tick + R.FLEE_MAX_TICKS;
  return {
    kind: "flee",
    step(b, tick) {
      const r = step(b, tick);
      const far = R.dist(b.location, creeper) > R.FLEE_TO;
      if (r === "arrived" || far) return ["done", { outcome: "got away", at: at(b) }];
      if (r === "stuck" || tick >= until) return ["failed", { outcome: "couldn't get away", at: at(b) }];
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
};

const interrupt = (b, why, extra = {}) => {
  if (!task) return;
  const t = task;
  b.stopMoving();
  t.cancel?.(b);
  task = undefined;
  if (t.id) reply(t.id, "failed", { why, ...extra, obs: observe(b) });
};

const reflexes = (b, tick) => {
  if (tick < reflexQuietUntil) return;
  let creeper;
  try {
    [creeper] = b.dimension.getEntities({ type: "minecraft:creeper", location: b.location, maxDistance: R.CREEPER_NEAR, closest: 1 });
  } catch {
    creeper = undefined;
  }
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
    creeper: creeper ? R.dist(b.location, creeper.location) : undefined,
    running: task?.kind,
  });
  if (!kind) return;
  interrupt(b, `interrupted: ${kind === "eat" ? "hungry, eating" : "a creeper is close, getting away"}`, { reflex: kind });
  const t = kind === "eat" ? eatTask(b, tick) : fleeTask(b, creeper.location, tick);
  if (t.fail) {
    // A reflex that can't run isn't tried again every step.
    reflexQuietUntil = tick + R.REFLEX_QUIET_TICKS;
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
      if (area) {
        command(world.getDimension(area.dim), R.areaRemove());
        area = undefined;
      }
      return;
    }
    if (died) return;
    const tick = system.currentTick;
    followArea(b);
    keepInventory(b);
    scanStep(b);
    reflexes(b, tick);
    if (task) {
      const out = task.step(b, tick);
      if (out) {
        if (task.kind !== "place") b.stopMoving();
        finish(b, out[0], out[1]);
      }
    }
  } catch (e) {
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

const removeLeftover = () => {
  const id = world.getDynamicProperty(BOT_ID);
  if (typeof id !== "string") return undefined;
  world.setDynamicProperty(BOT_ID, undefined);
  const old = world.getEntity?.(id);
  if (!old) return undefined;
  try {
    // A SimulatedPlayer handle has disconnect; a plain entity read back has remove.
    if (typeof old.disconnect === "function") old.disconnect();
    else old.remove();
  } catch {
    return undefined;
  }
  return id;
};

const spawnPoint = (at, dimension) => {
  if (at) return at;
  const s = world.getDefaultSpawnLocation();
  // Bedrock reports an unset spawn height as 32767: stand on the ground there instead.
  if (s.y <= 320) return s;
  const top = dimension.getTopmostBlock?.({ x: s.x, z: s.z });
  return { x: s.x, y: top ? top.location.y + 1 : 64, z: s.z };
};

// Starting a task: a refusal or failure answers at once; a task answers `running` now
// and its outcome later, from the loop.
const start = (q, made) => {
  if (made.refuse) return reply(q.id, "refused", { why: made.refuse });
  if (made.fail) return reply(q.id, "failed", { why: made.fail });
  task = { ...made, id: q.id };
  reply(q.id, "running", { verb: q.op });
};

const verbs = {
  go_to: (q, b, tick) => start(q, goToTask(q, b, tick)),
  collect: (q, b, tick) => start(q, collectTask(q, b, tick)),
  place: (q, b) => start(q, placeTask(q, b)),
  eat: (q, b, tick) => start(q, eatTask(b, tick)),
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
    b.respawn();
    const where = died;
    died = undefined;
    const restored = restoreInventory(b);
    reply(q.id, "done", { died_at: where, restored, obs: observe(b) });
  },
};

const ops = {
  spawn(q) {
    if (live()) return reply(q.id, "failed", { why: "already spawned" });
    // A script /reload drops the handle but may leave the old body standing: found by
    // its recorded id, it is taken away before a second JB-Bot appears.
    const left = removeLeftover();
    const dimension = world.getDimension("minecraft:overworld");
    const where = spawnPoint(q.at, dimension);
    bot = spawnSimulatedPlayer({ dimension, ...where }, R.BOT_NAME, GameMode.Survival);
    world.setDynamicProperty(BOT_ID, bot.id);
    died = undefined;
    // The stable jbrain pack skips this body by its id (its welcome, Tricorder, death
    // and spawn-point hooks). Dynamic properties are per pack, so it can't read ours.
    system.sendScriptEvent?.("jb:botbody", JSON.stringify({ entity: bot.id }));
    const restored = restoreInventory(bot);
    area = undefined;
    followArea(bot);
    const fields = { entity: bot.id, at: where, restored };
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
    }
    reply(q.id, "done", { protected: protect.pending.length, loaded: protect.loaded });
  },
};

world.afterEvents.entityDie.subscribe((ev) => {
  const b = bot;
  if (!b || ev.deadEntity?.id !== b.id || ev.deadEntity.id !== world.getDynamicProperty(BOT_ID)) return;
  const { x, y, z } = b.location;
  died = { x, y, z };
  // The game dropped everything where it died (unless keepInventory is on, when the body
  // keeps it): giving it all back on respawn as well would duplicate it.
  if (!world.gameRules?.keepInventory) world.setDynamicProperty(BOT_INV, undefined);
  if (task) {
    const t = task;
    task = undefined;
    if (t.id) reply(t.id, "failed", { why: "the bot died", died_at: died });
  }
  reply(null, "died", { at: died, cause: ev.damageSource?.cause ?? null });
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
  try {
    if (ops[q.op]) return ops[q.op](q);
    const b = live();
    if (!b) return reply(q.id, "failed", { why: "no bot" });
    if (died && q.op !== "respawn") return reply(q.id, "failed", { why: "the bot is dead: respawn it first" });
    // One verb at a time: a new one waits for `stop`, never cuts in.
    if (task) return reply(q.id, "failed", { why: `busy with ${task.id ?? task.kind}` });
    verbs[q.op](q, b, system.currentTick);
  } catch (e) {
    reply(q.id, "failed", { why: String(e?.message ?? e).slice(0, 200) });
  }
});
