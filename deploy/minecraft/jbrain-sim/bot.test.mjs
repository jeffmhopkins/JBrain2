// node --test: the bot pack's bot.js end to end against the fake server and the fake
// server-gametest (plan MINECRAFT_BOT_PLAN §B0, §B1a, §B1b, §B1c). Laid out and run by the supervisor's
// test_minecraft_jbrain_bot.py, which copies the pack to ./bot.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { Dimension, ItemStack, sim, system, world } from "@minecraft/server";
import { gametest } from "@minecraft/server-gametest";
import * as R from "./bot/scripts/bot_rules.js";

world.getDimension = () => sim.overworld;
const bodies = [];
system.afterEvents.scriptEventReceive.subscribe((ev) => {
  if (ev.id === "jb:botbody") bodies.push({ message: ev.message, source: ev.sourceType });
});
await import("./bot/scripts/bot.js");

const send = (msg, source) => sim.scriptevent("jb:bot", JSON.stringify(msg), source);
const lines = () =>
  sim.logs.filter((l) => l.startsWith("[jbrain] ")).map((l) => JSON.parse(l.slice(9)));
const last = () => lines().at(-1);
const of = (id) => lines().filter((l) => l.id === id);
const final = (id) => of(id).find((l) => ["done", "failed", "refused"].includes(l.status));
const loops = (n) => sim.advance(n * R.LOOP_TICKS);
const strip = (l) => {
  const { obs: _obs, ...rest } = l;
  return rest;
};

const spawn = () => {
  send({ op: "spawn", id: "s" });
  return gametest.spawned.at(-1);
};

const protectNone = () => send({ op: "protect", id: "pn", mode: "replace", center: [0, 0, 0], points: [], done: true });

beforeEach(() => {
  send({ op: "stop", id: "cleanup-stop" });
  send({ op: "despawn", id: "cleanup" });
  // A replace with no last chunk: no test starts with another's protected points loaded.
  send({ op: "protect", id: "cleanup-protect", mode: "replace", center: [0, 0, 0], points: [] });
  // Not sim.reset(): that drops pending timeouts, and the pack's step loop is one.
  sim.logs.length = 0;
  sim.props.clear();
  sim.overworld = new Dimension();
  sim.timeOfDay = 1000;
  gametest.spawned.length = 0;
  bodies.length = 0;
  loops(1);
});

test("spawn makes one survival JB-Bot, records its id, tells the stable pack, and keeps its ground loaded", () => {
  const bot = spawn();
  assert.equal(bot.name, "JB-Bot");
  assert.equal(bot.gameMode, "Survival");
  assert.deepEqual(bot.location, { x: 0, y: 64, z: 0 });
  assert.equal(world.getDynamicProperty("jb:bot:id"), bot.id);
  assert.deepEqual(last(), { ev: "bot", id: "s", status: "done", entity: bot.id, at: { x: 0, y: 64, z: 0 }, restored: 0 });
  assert.deepEqual(bodies, [{ message: JSON.stringify({ entity: bot.id }), source: "Server" }]);
  // A last body's areas cleared, then its own a tick on (the game won't re-add a name the
  // same tick it removes it).
  // In every dimension: a remove acts only in its own (the test's dimensions are one).
  assert.deepEqual(sim.overworld.commands, Array(3).fill(["tickingarea remove jb_bot", "tickingarea remove jb_bot_b"]).flat());
  loops(1);
  assert.deepEqual(sim.overworld.commands.slice(6), ["tickingarea add circle 0 64 0 4 jb_bot"]);
  send({ op: "spawn", id: "s2" });
  assert.equal(gametest.spawned.length, 1);
  assert.deepEqual(last(), { ev: "bot", id: "s2", status: "failed", why: "already spawned" });
});

test("with a bed of its own it spawns by it and respawns there, else at the world's spawn", () => {
  sim.overworld.setBlockAt({ x: 40, y: 70, z: -12 }, "minecraft:bed");
  world.setDynamicProperty("jb:bot:placed", JSON.stringify([[40, 70, -12, "minecraft:overworld", "bed"]]));
  const bot = spawn();
  assert.deepEqual(bot.location, { x: 40.5, y: 71, z: -11.5 });
  assert.deepEqual([bot.spawnPoint.x, bot.spawnPoint.y, bot.spawnPoint.z, bot.spawnPoint.dimension], [40, 71, -12, bot.dimension]);
  assert.deepEqual([last().at, last().spawn], [{ x: 40.5, y: 71, z: -11.5 }, true]);
  send({ op: "despawn", id: "d" });
  // A spot asked for (a pack push's spawn back where it stood) wins, and the respawn is
  // still by the bed.
  send({ op: "spawn", id: "s2", at: { x: 3, y: 64, z: 3 } });
  const there = gametest.spawned.at(-1);
  assert.deepEqual([there.location, there.spawnPoint.z, last().spawn], [{ x: 3, y: 64, z: 3 }, -12, true]);
  send({ op: "despawn", id: "d2" });
  // Its bed gone: the world's spawn, as before.
  sim.overworld.setBlockAt({ x: 40, y: 70, z: -12 }, "minecraft:air");
  assert.deepEqual(spawn().location, { x: 0, y: 64, z: 0 });
});

test("a bed whose ground won't take the body falls back to the world's spawn, keeping its respawn", () => {
  sim.overworld.setBlockAt({ x: 40, y: 70, z: -12 }, "minecraft:bed");
  world.setDynamicProperty("jb:bot:placed", JSON.stringify([[40, 70, -12, "minecraft:overworld", "bed"]]));
  sim.refuseSpawnAt = (w) => w.x === 40.5;
  const bot = spawn();
  sim.refuseSpawnAt = undefined;
  assert.deepEqual([bot.location, bot.spawnPoint, last().spawn], [{ x: 0, y: 64, z: 0 }, { x: 40, y: 71, z: -12, dimension: bot.dimension }, true]);
});

test("the ticking area follows the bot once it nears the edge, and goes with a despawn", () => {
  const bot = spawn();
  loops(1);
  bot.location = { x: 40, y: 64, z: 0 };
  loops(1);
  assert.equal(sim.overworld.commands.length, 7);
  // Moved: the next added under the other name before the last goes, so it always has one.
  bot.location = { x: 50, y: 70, z: 0 };
  loops(1);
  assert.deepEqual(sim.overworld.commands.slice(7), ["tickingarea add circle 50 70 0 4 jb_bot_b", "tickingarea remove jb_bot"]);
  bot.location = { x: 100, y: 70, z: 0 };
  loops(1);
  assert.deepEqual(sim.overworld.commands.slice(9), ["tickingarea add circle 100 70 0 4 jb_bot", "tickingarea remove jb_bot_b"]);
  assert.equal([...sim.areas.values()].filter((a) => a.live).length, 1);
  send({ op: "despawn", id: "d" });
  assert.equal(sim.overworld.commands.at(-1), "tickingarea remove jb_bot");
  assert.equal([...sim.areas.values()].filter((a) => a.live).length, 0);
});

test("a ticking area the game refuses is tried again a while on, not every tick", () => {
  const bot = spawn();
  sim.areasMax = 0;
  loops(5);
  const adds = () => sim.overworld.commands.filter((c) => c.startsWith("tickingarea add")).length;
  assert.equal(adds(), 1);
  sim.areasMax = 10;
  loops(120);
  assert.equal(adds(), 2);
  assert.equal([...sim.areas.values()].filter((a) => a.live).length, 1);
  assert.ok(bot);
});

test("a name the game holds that the pack lost track of is passed over for the other", () => {
  spawn();
  // Left by a body somewhere the clears didn't reach: the first add under it is refused.
  sim.areas.set("jb_bot", { live: true, line: "stale" });
  loops(1);
  loops(110);
  const adds = sim.overworld.commands.filter((c) => c.startsWith("tickingarea add"));
  assert.deepEqual(adds, ["tickingarea add circle 0 64 0 4 jb_bot", "tickingarea add circle 0 64 0 4 jb_bot_b"]);
});

test("despawn keeps the inventory, and the next spawn puts it back", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:oak_log", 5));
  bot.inventory.setItem(12, new ItemStack("minecraft:stick", 3));
  send({ op: "despawn", id: "d" });
  assert.equal(bot.disconnected, true);
  assert.equal(world.getDynamicProperty("jb:bot:id"), undefined);
  assert.equal(last().status, "done");
  const again = spawn();
  assert.notEqual(again, bot);
  assert.equal(last().restored, 2);
  sim.flush(); // put back a tick on, once the new body's inventory is there
  assert.equal(again.inventory.getItem(0).amount, 5);
  assert.equal(again.inventory.getItem(12).typeId, "minecraft:stick");
  send({ op: "despawn", id: "d2" });
  send({ op: "despawn", id: "d3" });
  assert.deepEqual(last(), { ev: "bot", id: "d3", status: "failed", why: "no bot" });
});

test("it puts on the best armor it carries, and wears it again after a despawn", () => {
  const bot = spawn();
  bot.equipment.Head = new ItemStack("minecraft:leather_helmet", 1);
  bot.inventory.setItem(2, new ItemStack("minecraft:iron_helmet", 1));
  bot.inventory.setItem(3, new ItemStack("minecraft:iron_chestplate", 1));
  // Within a second (bot.js WEAR_EVERY), wherever the test's clock stands.
  loops(4);
  assert.equal(bot.equipment.Head.typeId, "minecraft:iron_helmet");
  assert.equal(bot.equipment.Chest.typeId, "minecraft:iron_chestplate");
  assert.equal(bot.inventory.getItem(3), undefined);
  const held = (b) => [...Array(b.inventory.size).keys()].map((i) => b.inventory.getItem(i)?.typeId).filter(Boolean);
  assert.deepEqual(held(bot), ["minecraft:leather_helmet"]);
  send({ op: "observe", id: "o" });
  assert.deepEqual(final("o").obs.worn, { Head: "iron_helmet", Chest: "iron_chestplate" });
  send({ op: "despawn", id: "d" });
  const again = spawn();
  assert.equal(last().restored, 3);
  sim.flush();
  assert.equal(again.equipment.Chest.typeId, "minecraft:iron_chestplate");
  assert.deepEqual(held(again), ["minecraft:leather_helmet"]);
});

test("a body a script reload left behind is found by its id and removed first", () => {
  const old = { id: "-77", typeId: "minecraft:player", disconnected: false, disconnect() { this.disconnected = true; } };
  world.getEntity = (id) => (id === old.id ? old : undefined);
  world.setDynamicProperty("jb:bot:id", old.id); // the handle is gone, the id isn't
  world.setDynamicProperty("jb:bot:id:at", 0);
  const bot = spawn();
  assert.equal(old.disconnected, true);
  assert.equal(world.getDynamicProperty("jb:bot:id"), bot.id);
  assert.equal(last().removed, "-77");
  delete world.getEntity;
});

test("a body left where it can't be found yet is kept and taken away once it can be", () => {
  const old = { id: "-78", typeId: "minecraft:player", disconnected: false, disconnect() { this.disconnected = true; } };
  let loaded = false;
  world.getEntity = (id) => (id === old.id && loaded ? old : undefined);
  world.setDynamicProperty("jb:bot:id", old.id);
  world.setDynamicProperty("jb:bot:id:at", 0);
  spawn();
  assert.equal("removed" in last(), false);
  assert.deepEqual(JSON.parse(world.getDynamicProperty("jb:bot:left")).map(([id]) => id), ["-78"]);
  // Its chunk loads: taken away within the sweep's period, whatever tick the loop is on.
  loaded = true;
  loops(200 / R.LOOP_TICKS + 1);
  assert.equal(old.disconnected, true);
  assert.equal(world.getDynamicProperty("jb:bot:left"), undefined);
  delete world.getEntity;
});

test("a recorded body from before a restart is forgotten, never looked for", () => {
  let asked = 0;
  world.getEntity = () => {
    asked += 1;
    return undefined;
  };
  for (const at of [undefined, Number.MAX_SAFE_INTEGER]) {
    world.setDynamicProperty("jb:bot:id", "-4294967297");
    world.setDynamicProperty("jb:bot:id:at", at);
    spawn();
    assert.equal(world.getDynamicProperty("jb:bot:left"), undefined);
    send({ op: "despawn", id: "d" });
  }
  assert.equal(asked, 0);
  delete world.getEntity;
});

test("a kept id is never the bot it has now, a mob, or one from before a restart", () => {
  const bot = spawn();
  const mob = { id: "-90", typeId: "minecraft:wolf", removed: false, remove() { this.removed = true; } };
  const me = { id: bot.id, typeId: "minecraft:player", disconnected: false, disconnect() { this.disconnected = true; } };
  world.getEntity = (id) => (id === mob.id ? mob : id === bot.id ? me : undefined);
  // The bot's own id (handed out again after a restart), a wolf's, and one kept at a tick
  // past the clock (from before the restart).
  world.setDynamicProperty("jb:bot:left", JSON.stringify([[bot.id, 0], ["-90", 0], ["-91", Number.MAX_SAFE_INTEGER]]));
  loops(200 / R.LOOP_TICKS + 1);
  assert.equal(mob.removed, false);
  assert.equal(me.disconnected, false);
  assert.deepEqual(JSON.parse(world.getDynamicProperty("jb:bot:left")).map(([id]) => id), [bot.id, "-90"]);
  delete world.getEntity;
});

test("a bot whose recorded id isn't its own is no bot: the name or a tag never counts", () => {
  spawn();
  world.setDynamicProperty("jb:bot:id", "someone-else");
  send({ op: "observe", id: "o" });
  assert.deepEqual(last(), { ev: "bot", id: "o", status: "failed", why: "no bot" });
});

test("go_to {x, z} walks a long trip as hops of 16 at the standing height", () => {
  const bot = spawn();
  bot.auto = true;
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  assert.deepEqual(last(), { ev: "bot", id: "g", status: "running", verb: "go_to" });
  loops(8);
  assert.deepEqual(bot.navigations, [{ x: 16, y: 64, z: 0 }, { x: 32, y: 64, z: 0 }, { x: 48, y: 64, z: 0 }]);
  const done = final("g");
  assert.deepEqual(strip(done), { ev: "bot", id: "g", status: "done", outcome: "arrived", at: { x: 48, y: 64, z: 0 } });
  assert.equal(done.obs.pos.x, 48);
});

test("a long trip is run straight at, hop by hop, pathing only where a run fails", () => {
  const bot = direct();
  bot.straight = true;
  const sprints = [];
  Object.defineProperty(bot, "isSprinting", { set: (v) => sprints.push(v), get: () => sprints.at(-1) ?? false, configurable: true });
  send({ op: "go_to", id: "g", to: { x: R.STRAIGHT_FROM + 16, z: 0 } });
  for (let i = 0; i < 60 && !final("g"); i++) loops(1);
  assert.equal(final("g").status, "done", JSON.stringify(final("g")));
  assert.equal(bot.navigations.length, 0);
  assert.ok(bot.moves.length >= 5);
  assert.ok(sprints.includes(true));
  // Walked: no run left on for what comes next.
  loops(1);
  assert.equal(bot.isSprinting, false);
});

test("go_to stands past a tree's crown, and uses a given height as it is", () => {
  const bot = spawn();
  bot.auto = true;
  for (const y of [64, 65, 66]) sim.overworld.setBlockAt({ x: 10, y, z: 0 }, "minecraft:oak_log");
  sim.overworld.setBlockAt({ x: 10, y: 67, z: 0 }, "minecraft:oak_leaves");
  send({ op: "go_to", id: "g", to: { x: 10, z: 0 } });
  loops(3);
  assert.deepEqual(bot.navigations[0], { x: 10, y: 67, z: 0 });
  send({ op: "go_to", id: "g2", to: { x: 20, y: 70, z: 0 } });
  loops(3);
  assert.deepEqual(bot.navigations.at(-1), { x: 20, y: 70, z: 0 });
  assert.equal(final("g2").status, "done");
});

test("a partial hop bends to each side, is walked straight at, then is re-planned shorter, and the third length is stuck", () => {
  const bot = spawn();
  sim.overworld.solidGround = true;
  bot.fullPath = false;
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  const n = R.DETOUR_TURNS.length;
  // The direct move only once every heading at the length came back partial.
  loops(n);
  assert.deepEqual([bot.navigations.length, bot.moves.length], [n, 0]);
  loops(1);
  assert.deepEqual(bot.moves, [{ x: 16, y: 64, z: 0, faceTarget: true }]);
  for (let i = 0; i < 100 && !final("g"); i++) loops(5);
  assert.equal(bot.navigations.length, 3 * n);
  assert.deepEqual([0, n, 2 * n].map((i) => bot.navigations[i].x), [16, 8, 4]);
  assert.deepEqual(bot.moves.map((m) => m.x), [16, 8, 4]);
  // The second try at 16 blocks is bent off the straight line.
  assert.notEqual(Math.round(bot.navigations[1].z), 0);
  assert.equal(bot.jumps, 0);
  assert.deepEqual(strip(final("g")), { ev: "bot", id: "g", status: "failed", outcome: "stuck", at: { x: 0, y: 64, z: 0 } });
});

test("the hop onto the target's own column is never bent, so a stall there ends stuck", () => {
  const bot = spawn();
  bot.fullPath = false;
  send({ op: "go_to", id: "g", to: { x: 3, z: 0 } });
  loops(4 * R.DETOUR_TURNS.length);
  assert.deepEqual(bot.navigations.map((n) => [n.x, n.z]), [[3, 0], [3, 0], [3, 0]]);
  assert.equal(final("g").outcome, "stuck");
});

test("a hop that stops gaining fails too, and a trip that never arrives times out", () => {
  const bot = spawn();
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  sim.advance(R.HOP_TRIES * R.DETOUR_TURNS.length * (R.STUCK_TICKS + 2 * R.LOOP_TICKS));
  assert.equal(final("g").outcome, "stuck");
  // No direct move here: unset ground reads as air, so every one is a drop it refuses.
  assert.equal(bot.moves.length, 0);
  send({ op: "go_to", id: "t", to: { x: 40, z: 0 } });
  for (let t = 0; t < 40 * 5 * 20 + 100 && !final("t"); t += 30) {
    bot.location = { ...bot.location, x: bot.location.x + 0.2 };
    sim.advance(30);
  }
  assert.deepEqual([final("t").outcome, final("t").status], ["timeout", "failed"]);
});

// The direct move (§B1 "walking fallback"): a bot on solid ground whose every heading
// came back partial, so its next step is the straight walk at the 16-block hop.
const direct = () => {
  const bot = spawn();
  sim.overworld.solidGround = true;
  bot.fullPath = false;
  return bot;
};
const toDirect = () => loops(R.DETOUR_TURNS.length + 1);

test("a read in a chunk not yet loaded is waited out a moment, not the task's end", () => {
  const bot = direct();
  bot.straight = true;
  const move = bot.moveToLocation.bind(bot);
  let left = 3;
  const unloaded = "Trying to access location (-27.0, 319.0, -270.0) which is not in a chunk currently loaded and ticking.";
  bot.moveToLocation = (loc, o) => {
    if (left > 0) {
      left -= 1;
      throw new Error(unloaded);
    }
    return move(loc, o);
  };
  send({ op: "go_to", id: "g", to: { x: 40, z: 0 } });
  for (let i = 0; i < 60 && !final("g"); i++) loops(1);
  assert.equal(final("g").outcome, "arrived", JSON.stringify(final("g")));
  // One that never loads still ends, saying why.
  bot.moveToLocation = () => {
    throw new Error(unloaded);
  };
  send({ op: "go_to", id: "h", to: { x: 0, z: 0 } });
  for (let i = 0; i < R.UNLOADED_LOOPS + 20 && !final("h"); i++) loops(1);
  assert.match(final("h").why, /not in a chunk currently loaded/);
});

test("a walk to a spot far off, its chunk not loaded yet, still sets out", () => {
  direct();
  const real = sim.overworld.getTopmostBlock.bind(sim.overworld);
  const unloaded = "Trying to access location (100.0, 64.0, 0.0) which is not in a chunk currently loaded and ticking.";
  // As the game: a top handed back for a column a hundred blocks out, whose reads throw.
  sim.overworld.getTopmostBlock = (l) =>
    Math.floor(l.x) === 100 && Math.floor(l.z) === 0
      ? {
          location: { x: 100, y: 64, z: 0 },
          get typeId() {
            throw new Error(unloaded);
          },
        }
      : real(l);
  try {
    send({ op: "go_to", id: "g", to: { x: 100.5, y: 64, z: 0.5 } });
    assert.equal(last().status, "running", JSON.stringify(last()));
  } finally {
    sim.overworld.getTopmostBlock = real;
  }
});

test("a direct move that arrives carries the trip on, hop by hop", () => {
  const bot = direct();
  bot.straight = true;
  send({ op: "go_to", id: "g", to: { x: 40, z: 0 } });
  for (let i = 0; i < 40 && !final("g"); i++) loops(1);
  assert.deepEqual(bot.moves.map((m) => m.x), [16, 32, 40]);
  assert.equal(final("g").outcome, "arrived");
});

test("a direct move jumps a 1-block step once it stalls there, and only climbs a 2-block wall", () => {
  const bot = direct();
  sim.overworld.setBlockAt({ x: 1, y: 64, z: 0 }, "minecraft:stone");
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  assert.equal(bot.moves.length, 1);
  loops(1);
  assert.equal(bot.jumps, 0);
  loops(2);
  assert.equal(bot.jumps, 1);
  send({ op: "stop", id: "st" });
  sim.overworld.setBlockAt({ x: 1, y: 65, z: 0 }, "minecraft:stone");
  const n0 = bot.navigations.length;
  send({ op: "go_to", id: "g2", to: { x: 50, z: 0 } });
  toDirect();
  loops(4);
  // No protected points and no pickaxe: the wall isn't dug, and the length's try is over.
  assert.deepEqual([bot.jumps, bot.breaking.length], [1, 0]);
  assert.equal(bot.navigations[n0 + R.DETOUR_TURNS.length].x, 8);
});

// A 2-block stone face one column east of a bot at (0, 64, 0) on the plain ground.
const face = () => {
  const bot = direct();
  sim.overworld.setBlockAt({ x: 1, y: 64, z: 0 }, "minecraft:stone");
  sim.overworld.setBlockAt({ x: 1, y: 65, z: 0 }, "minecraft:stone");
  bot.inventory.setItem(20, new ItemStack("minecraft:wooden_pickaxe", 1));
  return bot;
};

test("a direct move stalled at a 2-block face digs a step into it and climbs on", () => {
  const bot = face();
  protectNone();
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  loops(3);
  // Only the block in the way: the headroom over the bot and the one above it are open.
  assert.deepEqual(bot.breaking, [{ x: 1, y: 65, z: 0 }]);
  assert.equal(bot.inventory.getItem(8).typeId, "minecraft:wooden_pickaxe");
  assert.equal(sim.overworld.getBlock({ x: 1, y: 65, z: 0 }).typeId, "minecraft:air");
  const [jumps, moves] = [bot.jumps, bot.moves.length];
  loops(1);
  // Then the jump onto the step, and the straight walk again.
  assert.deepEqual([bot.jumps, bot.moves.length], [jumps + 1, moves + 1]);
  assert.equal(bot.moves.at(-1).x, 16);
  assert.equal(final("g"), undefined);
});

test("a climb never digs a player's block, near a protected point, without a pickaxe, or by lava", () => {
  // First: a despawn keeps the inventory, so a later body comes back with the pickaxe.
  const cases = [
    ["no pickaxe", (bot) => { bot.inventory.setItem(20, undefined); protectNone(); }],
    ["cobblestone", (bot) => { sim.overworld.setBlockAt({ x: 1, y: 65, z: 0 }, "minecraft:cobblestone"); protectNone(); }],
    ["protected", () => send({ op: "protect", id: "pp", mode: "replace", center: [0, 0, 0], points: [[3, 65, 3, 0]], done: true })],
    ["lava", () => { sim.overworld.setBlockAt({ x: 1, y: 66, z: 0 }, "minecraft:lava"); protectNone(); }],
    ["not sent", () => {}],
    // Points from long before the trip may lack a bed or a place saved since.
    ["stale", () => { protectNone(); sim.advance(R.PROTECT_FRESH_TICKS + R.LOOP_TICKS); }],
    // A block standing in water (a swamp's roots) would leave a source where it was: its
    // own check, and the one on the blocks dug beside it.
    ["waterlogged", () => { sim.overworld.waterlogged = new Set(["1,65,0"]); protectNone(); }],
  ];
  for (const [name, set] of cases) {
    const bot = face();
    set(bot);
    send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
    toDirect();
    loops(4);
    assert.deepEqual(bot.breaking, [], name);
    assert.equal(bot.navigations[R.DETOUR_TURNS.length].x, 8, name);
    send({ op: "stop", id: "st" });
    send({ op: "despawn", id: "d" });
  }
  sim.overworld.waterlogged = undefined;
});

test("with no pickaxe, a hop's last try digs soft stone by hand to climb out", () => {
  const bot = face();
  bot.inventory.setItem(20, undefined);
  protectNone();
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  for (let i = 0; i < 400 && !bot.breaking.length && !final("g"); i++) {
    // The points stay fresh, as the backend sends them before each verb.
    if (i % 20 === 0) protectNone();
    loops(1);
  }
  assert.deepEqual(bot.breaking, [{ x: 1, y: 65, z: 0 }], JSON.stringify(final("g")));
  // The pathed headings were all tried first, at every length.
  assert.ok(bot.navigations.length >= R.HOP_TRIES * R.DETOUR_TURNS.length);
});

test("a climb digs again what falls back in, checking it first", () => {
  const bot = face();
  protectNone();
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  loops(3);
  assert.deepEqual(bot.breaking, [{ x: 1, y: 65, z: 0 }]);
  // Gravel falls into the cleared block before the climb's next loop.
  sim.overworld.setBlockAt({ x: 1, y: 65, z: 0 }, "minecraft:gravel");
  const jumps = bot.jumps;
  loops(1);
  assert.equal(bot.breaking.length, 2);
  assert.equal(bot.jumps, jumps);
  loops(1);
  assert.equal(bot.jumps, jumps + 1);
  // The same kind falling back in looks like a dig still going: it is dug again once no
  // dig would take that long.
  send({ op: "stop", id: "st0" });
  sim.overworld.setBlockAt({ x: 1, y: 65, z: 0 }, "minecraft:stone");
  protectNone();
  const n0 = bot.breaking.length;
  send({ op: "go_to", id: "g1", to: { x: 50, z: 0 } });
  toDirect();
  loops(3);
  const n1 = bot.breaking.length;
  assert.equal(n1, n0 + 1);
  sim.overworld.setBlockAt({ x: 1, y: 65, z: 0 }, "minecraft:stone");
  loops(1);
  assert.equal(bot.breaking.length, n1);
  sim.advance(R.REDIG_TICKS);
  assert.equal(bot.breaking.length, n1 + 1);
  // What falls back in is checked like the first: a player's block is left, and the try ends.
  send({ op: "stop", id: "st" });
  sim.overworld.setBlockAt({ x: 1, y: 65, z: 0 }, "minecraft:stone");
  protectNone();
  send({ op: "go_to", id: "g2", to: { x: 50, z: 0 } });
  toDirect();
  loops(3);
  sim.overworld.setBlockAt({ x: 1, y: 65, z: 0 }, "minecraft:cobblestone");
  const broke = bot.breaking.length;
  loops(2);
  assert.equal(bot.breaking.length, broke);
});

test("a direct move on a canopy digs the leaf underfoot instead of walking off its edge", () => {
  const bot = direct();
  // Standing on leaves at y 70 over open air down to the ground at 63... too far, then
  // a lower layer 2 under the leaf.
  for (let x = -2; x <= 2; x++) for (let y = 64; y <= 69; y++) sim.overworld.setBlockAt({ x, y, z: 0 }, "minecraft:air");
  sim.overworld.setBlockAt({ x: 0, y: 69, z: 0 }, "minecraft:oak_leaves");
  sim.overworld.setBlockAt({ x: 0, y: 67, z: 0 }, "minecraft:oak_leaves");
  bot.location = { x: 0.5, y: 70, z: 0.5 };
  protectNone();
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  loops(2);
  assert.deepEqual(bot.breaking, [{ x: 0, y: 69, z: 0 }]);
  const jumps = bot.jumps;
  loops(1);
  // Dug and dropped: no jump, the straight walk again.
  assert.equal(bot.jumps, jumps);
  assert.equal(final("g"), undefined);
  // Without fresh points it never digs: the drop ends the try.
  send({ op: "stop", id: "st" });
  sim.overworld.setBlockAt({ x: 0, y: 69, z: 0 }, "minecraft:oak_leaves");
  send({ op: "protect", id: "pz", mode: "replace", center: [0, 0, 0], points: [] });
  const n = bot.breaking.length;
  send({ op: "go_to", id: "g2", to: { x: 50, z: 0 } });
  toDirect();
  loops(3);
  assert.equal(bot.breaking.length, n);
});

test("on a canopy over its goal, it digs down through the leaves a level at a time", () => {
  const bot = direct();
  for (let y = 64; y <= 69; y++) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, "minecraft:oak_leaves");
  bot.location = { x: 0.5, y: 70, z: 0.5 };
  protectNone();
  send({ op: "go_to", id: "g", to: { x: 0.5, y: 64, z: 0.5 } });
  for (let i = 0; i < 40 && bot.breaking.length < 2; i++) {
    loops(1);
    // As the game: the body falls into the leaf dug under it.
    if (sim.overworld.getBlock({ x: 0, y: Math.floor(bot.location.y) - 1, z: 0 }).typeId === "minecraft:air") bot.location = { ...bot.location, y: bot.location.y - 1 };
  }
  assert.deepEqual(bot.breaking.slice(0, 2), [{ x: 0, y: 69, z: 0 }, { x: 0, y: 68, z: 0 }]);
});

test("in a pit under its goal, it digs a stair up one way till level with it", () => {
  const bot = direct();
  bot.straight = true;
  // As the game: no walking into solid blocks, and no more than a step up at a time.
  const move = bot.moveToLocation.bind(bot);
  bot.moveToLocation = (loc, o) => {
    const at = { x: Math.floor(loc.x), y: Math.floor(loc.y), z: Math.floor(loc.z) };
    const body = [at, { ...at, y: at.y + 1 }].map((l) => sim.overworld.getBlock(l).typeId);
    if (body.some((id) => id !== "minecraft:air") || at.y > Math.floor(bot.location.y) + 1) return bot.moves.push({ ...loc, ...o });
    return move(loc, o);
  };
  for (let y = 59; y <= 63; y++) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, "minecraft:air");
  bot.location = { x: 0.5, y: 59, z: 0.5 };
  protectNone();
  send({ op: "go_to", id: "g", to: { x: 0.5, y: 64, z: 0.5 } });
  for (let i = 0; i < 400 && !final("g"); i++) loops(1);
  assert.equal(final("g").outcome, "arrived", JSON.stringify(final("g")));
  assert.ok(bot.location.y >= 62, JSON.stringify(bot.location));
  // Dug one way: east.
  assert.equal(sim.overworld.getBlock({ x: 1, y: 60, z: 0 }).typeId, "minecraft:air");
});

test("in an open cave under its goal, with no wall to dig a stair into, it towers up on blocks", () => {
  const bot = spawn();
  bot.straight = true;
  // A floor and nothing else: every heading is open at its feet.
  for (let x = -3; x <= 3; x++) for (let z = -3; z <= 3; z++) sim.overworld.setBlockAt({ x, y: 63, z }, "minecraft:stone");
  bot.inventory.setItem(4, new ItemStack("minecraft:cobblestone", 16));
  bot.location = { x: 0.5, y: 64, z: 0.5 };
  // As the game: a jump lifts it, and it lands on what is under it.
  bot.jump = () => {
    bot.location = { ...bot.location, y: bot.location.y + 1.1 };
    return true;
  };
  const move = bot.moveToLocation.bind(bot);
  bot.moveToLocation = (loc, o) => (loc.y > Math.floor(bot.location.y) + 1 ? bot.moves.push({ ...loc, ...o }) : move(loc, o));
  protectNone();
  send({ op: "go_to", id: "g", to: { x: 0.5, y: 72, z: 0.5 } });
  for (let i = 0; i < 600 && !final("g"); i++) {
    loops(1);
    let y = Math.floor(bot.location.y);
    while (y > 63 && sim.overworld.getBlock({ x: 0, y: y - 1, z: 0 }).typeId === "minecraft:air") y -= 1;
    // A jump (1.1 up) hangs a loop, as it is in the air that long.
    if (bot.location.y - y > 1.5) bot.location = { ...bot.location, y };
  }
  assert.equal(final("g").outcome, "arrived", JSON.stringify(final("g")) + JSON.stringify(bot.location));
  assert.equal(sim.overworld.getBlock({ x: 0, y: 64, z: 0 }).typeId, "minecraft:cobblestone");
});

test("leaves at head height over open feet are dug, and the walk goes on with no jump", () => {
  const bot = direct();
  sim.overworld.setBlockAt({ x: 1, y: 65, z: 0 }, "minecraft:oak_leaves");
  protectNone();
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  loops(3);
  assert.deepEqual(bot.breaking, [{ x: 1, y: 65, z: 0 }]);
  const [jumps, moves] = [bot.jumps, bot.moves.length];
  loops(1);
  assert.deepEqual([bot.jumps, bot.moves.length], [jumps, moves + 1]);
});

test("a direct move never wades into water 2 deep", () => {
  const bot = direct();
  for (const y of [62, 63]) sim.overworld.setBlockAt({ x: 1, y, z: 0 }, "minecraft:water");
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  assert.equal(bot.moves.length, 0);
});

test("a climb gives up on a face it can't clear", () => {
  const bot = face();
  protectNone();
  bot.breaks = false;
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  loops(3);
  assert.equal(bot.breaking.length, 1);
  // The break never takes: the climb's time runs out and the try is over.
  sim.advance(R.CLIMB_TICKS + 2 * R.LOOP_TICKS);
  assert.ok(bot.stoppedBreaking >= 1);
  assert.equal(bot.navigations[R.DETOUR_TURNS.length].x, 8);
});

test("in water a direct move jumps every step while it swims on, and stop ends it", () => {
  const bot = direct();
  for (let x = 0; x <= 20; x++) sim.overworld.setBlockAt({ x, y: 63, z: 0 }, "minecraft:water");
  bot.location = { x: 0, y: 63, z: 0 };
  bot.isInWater = true;
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  assert.equal(bot.moves.length, 1);
  for (let i = 0; i < 6; i++) {
    bot.location = { ...bot.location, x: bot.location.x + 0.5 };
    loops(1);
  }
  assert.equal(bot.jumps, 6);
  assert.equal(final("g"), undefined);
  const stopped = bot.stopped;
  send({ op: "stop", id: "st" });
  assert.ok(bot.stopped > stopped);
  loops(10);
  assert.deepEqual([bot.jumps, bot.moves.length], [6, 1]);
  assert.match(final("g").why, /stopped/);
});

test("wading at a bank too high to jump, it puts a block under its feet and walks on", () => {
  const bot = direct();
  sim.overworld.setBlockAt({ x: 0, y: 63, z: 0 }, "minecraft:water");
  for (const y of [63, 64]) for (let z = -1; z <= 1; z++) sim.overworld.setBlockAt({ x: 1, y, z }, "minecraft:dirt");
  bot.inventory.setItem(4, new ItemStack("minecraft:dirt", 8));
  bot.location = { x: 0.5, y: 63, z: 0.5 };
  bot.isInWater = true;
  protectNone();
  send({ op: "go_to", id: "g", to: { x: 50, z: 0.5 } });
  toDirect();
  for (let i = 0; i < 8 && !bot.impulses.length; i++) loops(1);
  assert.ok(bot.impulses.length >= 1 && bot.impulses[0].y > 0, JSON.stringify(bot.impulses));
  assert.equal(bot.jumps, 0);
  // Lifted, as the game: the block goes in the water under it.
  bot.location = { ...bot.location, y: 64.1 };
  loops(1);
  assert.equal(sim.overworld.getBlock({ x: 0, y: 63, z: 0 }).typeId, "minecraft:dirt");
  bot.isInWater = false;
  bot.location = { ...bot.location, y: 64 };
  const moves = bot.moves.length;
  loops(3);
  assert.equal(final("g"), undefined);
  assert.ok(bot.moves.length > moves);
});

test("a direct move never starts into lava, onto magma, or at a target standing on lava", () => {
  const n = R.DETOUR_TURNS.length;
  const cases = [
    [{ x: 1, y: 64, z: 0 }, "minecraft:lava"],
    [{ x: 1, y: 63, z: 0 }, "minecraft:magma"],
    [{ x: 16, y: 63, z: 0 }, "minecraft:lava"],
  ];
  for (const [loc, id] of cases) {
    const bot = direct();
    sim.overworld.setBlockAt(loc, id);
    send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
    toDirect();
    loops(1);
    assert.equal(bot.moves.length, 0, id);
    // The refused move was the length's last heading: the next is half as long.
    assert.equal(bot.navigations.length, n + 1);
    assert.equal(bot.navigations[n].x, 8);
    send({ op: "stop", id: "st" });
    send({ op: "despawn", id: "d" });
  }
});

test("a moving direct move stops short of lava 2 columns ahead, at 1.1 blocks a step", () => {
  const bot = direct();
  // From 0.8 at 1.1 a step, a one-block look read columns 1 and 2, then stood in 3.
  bot.location = { x: 0.8, y: 64, z: 0.5 };
  sim.overworld.setBlockAt({ x: 3, y: 64, z: 0 }, "minecraft:lava");
  send({ op: "go_to", id: "g", to: { x: 50, z: 0.5 } });
  toDirect();
  assert.equal(bot.moves.length, 1);
  const stopped = bot.stopped;
  for (let i = 0; i < 5 && bot.stopped === stopped; i++) {
    bot.location = { ...bot.location, x: bot.location.x + 1.1 };
    loops(1);
  }
  assert.ok(bot.stopped > stopped);
  assert.ok(bot.location.x < 3, JSON.stringify(bot.location));
});

test("a diagonal direct move reads the columns beside its line", () => {
  const bot = direct();
  bot.location = { x: 0.5, y: 64, z: 0.5 };
  // The line runs through column (1, 1); the body's side clips (1, 0).
  sim.overworld.setBlockAt({ x: 1, y: 64, z: 0 }, "minecraft:lava");
  send({ op: "go_to", id: "g", to: { x: 50, z: 50 } });
  toDirect();
  assert.equal(bot.moves.length, 0);
  send({ op: "stop", id: "st" });
  sim.overworld.setBlockAt({ x: 1, y: 64, z: 0 }, undefined);
  send({ op: "go_to", id: "g2", to: { x: 50, z: 50 } });
  toDirect();
  assert.equal(bot.moves.length, 1);
});

test("a creeper cuts into a direct move with stopMoving, and the flee walks straight too", () => {
  const bot = direct();
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  assert.equal(bot.moves.length, 1);
  const stopped = bot.stopped;
  sim.overworld.spawnEntity("minecraft:creeper", { x: 2, y: 64, z: 0 });
  loops(1);
  assert.ok(bot.stopped > stopped);
  assert.equal(final("g").reflex, "flee");
  // The flee's hop is onto its own target, so after its one straight path it moves direct.
  loops(1);
  assert.equal(bot.moves.length, 2);
  assert.deepEqual([bot.moves[1].x, bot.moves[1].z], [-8, 0]);
});

test("a direct move never walks off a drop of more than 3 blocks, and stops at one ahead", () => {
  const bot = direct();
  for (let y = 59; y <= 63; y++) sim.overworld.setBlockAt({ x: 1, y, z: 0 }, "minecraft:air");
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  assert.equal(bot.moves.length, 0);
  send({ op: "stop", id: "st" });
  // A floor 3 down is a drop it takes.
  sim.overworld.setBlockAt({ x: 1, y: 60, z: 0 }, "minecraft:stone");
  send({ op: "go_to", id: "g2", to: { x: 50, z: 0 } });
  toDirect();
  assert.equal(bot.moves.length, 1);
  // The edge comes up mid-move: it stops there and the length's try is over.
  sim.overworld.setBlockAt({ x: 1, y: 60, z: 0 }, "minecraft:air");
  const stopped = bot.stopped;
  loops(1);
  assert.ok(bot.stopped > stopped);
  loops(1);
  assert.equal(bot.navigations.at(-1).x, 8);
});

test("on the corner of a block over open air, a walk first steps onto the block holding it", () => {
  const bot = direct();
  sim.advance(3);
  for (let y = 40; y <= 63; y++) sim.overworld.setBlockAt({ x: 1, y, z: 0 }, "minecraft:air");
  bot.location = { x: 1.2, y: 64, z: 0.5 };
  send({ op: "go_to", id: "g", to: { x: -50, z: 0 } });
  assert.deepEqual([bot.location.x, bot.location.z], [0.5, 0.5]);
  send({ op: "stop", id: "st" });
  // Its middle over ground: left where it stands.
  bot.location = { x: 0.9, y: 64, z: 0.5 };
  send({ op: "go_to", id: "g2", to: { x: -50, z: 0 } });
  assert.equal(bot.location.x, 0.9);
  send({ op: "stop", id: "st2" });
  // Nothing under it at all (a fall): left to fall.
  bot.location = { x: 1.5, y: 64, z: 0.5 };
  send({ op: "go_to", id: "g3", to: { x: -50, z: 0 } });
  assert.equal(bot.location.x, 1.5);
  send({ op: "stop", id: "st3" });
  // On farmland by a dip, its feet in the block it stands on: left there.
  sim.overworld.setBlockAt({ x: 0, y: 64, z: 0 }, "minecraft:farmland");
  sim.overworld.setBlockAt({ x: 1, y: 63, z: 0 }, "minecraft:stone");
  bot.location = { x: 0.8, y: 64.9375, z: 0.5 };
  send({ op: "go_to", id: "g4", to: { x: -50, z: 0 } });
  assert.equal(bot.location.x, 0.8);
});

test("on mud, its feet a little under the block's top, a direct move reads the ground ahead as level", () => {
  const bot = direct();
  sim.advance(3);
  for (let x = -2; x <= 30; x++) for (let z = -2; z <= 2; z++) sim.overworld.setBlockAt({ x, y: 64, z }, "minecraft:mud");
  bot.location = { x: 0.5, y: 64.875, z: 0.5 };
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  assert.equal(bot.moves.length, 1);
  loops(3);
  assert.equal(bot.jumps ?? 0, 0);
});

test("a go_to's height over open air, the ground sloping away under it, is walked to on that ground", () => {
  const bot = direct();
  bot.straight = true;
  send({ op: "go_to", id: "g", to: { x: 12.5, y: 66, z: 0.5 } });
  for (let i = 0; i < 60 && !final("g"); i++) loops(1);
  assert.deepEqual([final("g")?.status, final("g")?.outcome], ["done", "arrived"]);
  // The last hop was told the ground's height, not the one over the air.
  assert.equal(bot.moves.at(-1).y, 64);
  // Under the column's top (a mine, a cave) a height is kept: the move is told it.
  send({ op: "go_to", id: "g2", to: { x: 0.5, y: 50, z: 0.5 } });
  for (let i = 0; i < 6 && !final("g2"); i++) loops(1);
  assert.equal(bot.moves.at(-1).y, 50);
  send({ op: "stop", id: "st" });
});

test("at the bottom of a hole, a direct move with no step to climb gives up soon", () => {
  const bot = direct();
  // Past the spawn's set-down first: the sim's solid ground has no hole dug in it, so the
  // body would read as set in the ground and be put back on top.
  sim.advance(3);
  bot.location = { x: 0, y: 58, z: 0 };
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  toDirect();
  assert.equal(bot.moves.length, 1);
  loops(4);
  assert.ok(bot.navigations.length > R.DETOUR_TURNS.length);
  assert.equal(bot.navigations[R.DETOUR_TURNS.length].x, 8);
});

test("one verb at a time: a second waits for stop", () => {
  const bot = spawn();
  send({ op: "go_to", id: "g", to: { x: 30, z: 0 } });
  send({ op: "go_to", id: "g2", to: { x: 1, z: 0 } });
  assert.deepEqual(last(), { ev: "bot", id: "g2", status: "failed", why: "busy with g" });
  send({ op: "craft", id: "c", item: "stick", count: 4 });
  assert.equal(last().why, "busy with g");
  send({ op: "observe", id: "o" });
  assert.equal(last().running, "g"); // observing isn't a verb
  send({ op: "stop", id: "x" });
  assert.equal(strip(final("g")).why, "stopped");
  assert.deepEqual(last(), { ev: "bot", id: "x", status: "done", stopped: "g" });
  assert.ok(bot.stopped >= 1);
  send({ op: "go_to", id: "g3", to: { x: 1, z: 0 } });
  assert.equal(last().status, "running", JSON.stringify(last()));
});

test("collect waits for the protected points, then takes the nearest unprotected natural block", () => {
  const bot = spawn();
  send({ op: "collect", id: "c0", block: "oak_log", count: 1 });
  assert.deepEqual(last(), { ev: "bot", id: "c0", status: "refused", why: "protected points aren't loaded yet" });
  // Two chunks, the second marked done: only then do the points count.
  send({ op: "protect", id: "p1", mode: "replace", center: [0, 0, 0], points: [[20, 64, 20, 0]] });
  assert.deepEqual(last(), { ev: "bot", id: "p1", status: "done", protected: 1, loaded: false });
  send({ op: "collect", id: "c1", block: "oak_log", count: 1 });
  assert.equal(last().status, "refused");
  send({ op: "protect", id: "p2", mode: "add", points: [[100, 64, 100, 0]], done: true });
  assert.deepEqual(last(), { ev: "bot", id: "p2", status: "done", protected: 2, loaded: true });
  bot.auto = true;
  for (const x of [5, 7]) sim.overworld.setBlockAt({ x, y: 64, z: 0 }, "minecraft:oak_log");
  sim.overworld.setBlockAt({ x: 20, y: 64, z: 23 }, "minecraft:oak_log"); // a player's place
  // Something a player dropped when they died: not the bot's to take.
  sim.overworld.dropItem(new ItemStack("minecraft:diamond", 3), { x: 6, y: 64, z: 9 });
  send({ op: "collect", id: "c", block: "minecraft:oak_log", count: 2 });
  assert.equal(last().status, "running", JSON.stringify(last()));
  loops(30);
  const done = final("c");
  assert.deepEqual(strip(done), {
    ev: "bot", id: "c", status: "done", outcome: "count reached", block: "oak_log", broken: 2, count: 2, picked: { oak_log: 2 },
  });
  assert.equal(sim.overworld.getBlock({ x: 20, y: 64, z: 23 }).typeId, "minecraft:oak_log");
  assert.equal(done.obs.inv.diamond, undefined);
  assert.ok(sim.overworld.entities.some((e) => e.item?.typeId === "minecraft:diamond"));
});

test("collect takes ground cover only from near its own level, never down in a cave", () => {
  const bot = spawn();
  bot.auto = true;
  protectNone();
  // A pit's floor 8 under its ledge, dirt on it.
  sim.overworld.groundY = 50;
  try {
    for (let x = 2; x <= 6; x++) sim.overworld.setBlockAt({ x, y: 55, z: 0 }, "minecraft:stone");
    for (let x = -2; x <= 1; x++) sim.overworld.setBlockAt({ x, y: 63, z: 0 }, "minecraft:stone");
    sim.overworld.setBlockAt({ x: 4, y: 56, z: 0 }, "minecraft:dirt");
    send({ op: "collect", id: "c0", block: "dirt", count: 1 });
    loops(3);
    assert.match(final("c0").outcome, /^no more dirt in reach/, JSON.stringify(final("c0")));
    // Wood still comes from low down.
    sim.overworld.setBlockAt({ x: 4, y: 56, z: 0 }, "minecraft:oak_log");
    send({ op: "collect", id: "c1", block: "oak_log", count: 1 });
    loops(40);
    assert.equal(final("c1").outcome, "count reached", JSON.stringify(final("c1")));
  } finally {
    sim.overworld.groundY = 63;
  }
});

test("collect refuses what isn't natural, and says which tool or block is missing", () => {
  const bot = spawn();
  protectNone();
  send({ op: "collect", id: "w", block: "wheat", count: 1 });
  assert.deepEqual(last(), { ev: "bot", id: "w", status: "refused", why: "wheat isn't a natural block the bot may take" });
  send({ op: "collect", id: "s", block: "stone", count: 1 });
  assert.deepEqual(last(), { ev: "bot", id: "s", status: "failed", why: "needs a wooden_pickaxe or better" });
  bot.inventory.setItem(20, new ItemStack("minecraft:wooden_pickaxe", 1));
  send({ op: "collect", id: "n", block: "stone", count: 1 });
  loops(2);
  assert.equal(final("n").status, "failed");
  assert.match(final("n").outcome, /no more stone in reach within 32 blocks/);
  // With stone near: the pickaxe goes into the hotbar and is held for the break.
  bot.auto = true;
  sim.overworld.setBlockAt({ x: 4, y: 64, z: 0 }, "minecraft:stone");
  send({ op: "collect", id: "k", block: "stone", count: 1 });
  loops(10);
  assert.equal(bot.selectedSlotIndex, 8);
  assert.equal(bot.inventory.getItem(8).typeId, "minecraft:wooden_pickaxe");
  assert.deepEqual(final("k").picked, { cobblestone: 1 });
});

test("a block that won't break is given up on after its time", () => {
  const bot = spawn();
  protectNone();
  bot.auto = true;
  bot.breaks = false;
  sim.overworld.setBlockAt({ x: 4, y: 64, z: 0 }, "minecraft:dirt");
  send({ op: "collect", id: "c", block: "dirt", count: 1 });
  sim.advance(R.BREAK_MAX_TICKS + 10 * R.LOOP_TICKS);
  assert.equal(bot.stoppedBreaking, 1);
  assert.deepEqual([final("c").status, final("c").broken], ["failed", 0]);
});

test("craft uses our own recipes, needs a table for 3x3, and names what is missing", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:oak_log", 3));
  send({ op: "craft", id: "p", item: "planks", count: 8 });
  assert.deepEqual(strip(last()), { ev: "bot", id: "p", status: "done", item: "oak_planks", made: 8, crafts: 2 });
  assert.equal(bot.inventory.getItem(0).amount, 1);
  send({ op: "craft", id: "s", item: "stick", count: 4 });
  assert.equal(last().made, 4);
  // The last log goes whole: its slot is emptied, never set to a stack of 0.
  send({ op: "craft", id: "p2", item: "oak_planks", count: 4 });
  assert.equal(last().status, "done");
  assert.equal(bot.inventory.getItem(0), undefined);
  send({ op: "craft", id: "w", item: "wooden_pickaxe", count: 1 });
  assert.deepEqual(strip(last()), {
    ev: "bot", id: "w", status: "failed", why: "wooden_pickaxe needs a crafting table within 4 blocks", item: "wooden_pickaxe",
  });
  sim.overworld.setBlockAt({ x: 2, y: 64, z: 1 }, "minecraft:crafting_table");
  send({ op: "craft", id: "w2", item: "wooden_pickaxe", count: 1 });
  assert.equal(last().status, "done");
  assert.equal(last().obs.inv.wooden_pickaxe, 1);
  // At a table with no weapon, it arms itself from two of the planks and a stick.
  assert.equal(last().armed, "wooden_sword");
  assert.equal(last().obs.inv.wooden_sword, 1);
  assert.equal(last().obs.inv.oak_planks, 5);
  send({ op: "craft", id: "s2", item: "stick", count: 4 });
  assert.equal(last().armed, undefined);
  send({ op: "craft", id: "f", item: "furnace", count: 1 });
  assert.match(last().why, /missing 8 cobble \(has 0\)/);
  send({ op: "craft", id: "d", item: "diamond_pickaxe", count: 1 });
  assert.equal(last().why, "no recipe for diamond_pickaxe");
});

test("arming never spends what a craft just made", () => {
  const bot = spawn();
  sim.overworld.setBlockAt({ x: 2, y: 64, z: 1 }, "minecraft:crafting_table");
  bot.inventory.setItem(0, new ItemStack("minecraft:oak_log", 1));
  send({ op: "craft", id: "p", item: "planks", count: 4 });
  // The 4 planks were what was asked for, and nothing else can make a sword.
  assert.deepEqual([last().status, last().armed, last().obs.inv.oak_planks], ["done", undefined, 4]);
  bot.inventory.setItem(1, new ItemStack("minecraft:oak_log", 1));
  send({ op: "craft", id: "t", item: "crafting_table", count: 1 });
  // A log left over: that makes the sword, and the table stays.
  assert.deepEqual([last().armed, last().obs.inv.crafting_table, last().obs.inv.wooden_sword], ["wooden_sword", 1, 1]);
});

test("arming waits for room: a full inventory never makes a sword from dropped planks", () => {
  const bot = spawn();
  sim.overworld.setBlockAt({ x: 2, y: 64, z: 1 }, "minecraft:crafting_table");
  for (let i = 0; i < bot.inventory.size; i++) bot.inventory.setItem(i, new ItemStack("minecraft:cobblestone", 64));
  bot.inventory.setItem(0, new ItemStack("minecraft:oak_log", 1));
  bot.inventory.setItem(1, new ItemStack("minecraft:oak_log", 1));
  send({ op: "craft", id: "p", item: "planks", count: 4 });
  assert.equal(last().status, "done");
  assert.equal(last().armed, undefined);
  assert.equal(last().obs.inv.wooden_sword, undefined);
});

test("an unarmed bot arms itself from a log when it places a crafting table", () => {
  const bot = spawn();
  protectNone();
  bot.inventory.setItem(3, new ItemStack("minecraft:crafting_table", 1));
  bot.inventory.setItem(4, new ItemStack("minecraft:spruce_log", 1));
  sim.overworld.setBlockAt({ x: 0, y: 63, z: -1 }, "minecraft:grass_block");
  send({ op: "place", id: "t", block: "crafting_table" });
  loops(3);
  const got = final("t");
  assert.deepEqual([got.status, got.placed, got.armed], ["done", "crafting_table", "wooden_sword"]);
  assert.equal(got.obs.inv.wooden_sword, 1);
  assert.equal(got.obs.inv.spruce_log, undefined);
  assert.equal(got.obs.inv.spruce_planks, undefined);
  assert.equal(got.obs.inv.stick, 3);
});

test("place replaces leaf litter, and tries the next spot when the game places nothing", () => {
  const bot = spawn();
  protectNone();
  bot.inventory.setItem(3, new ItemStack("minecraft:dirt", 4));
  for (const [x, z] of [[0, -1], [1, 0], [-1, 0], [0, 1]]) {
    sim.overworld.setBlockAt({ x, y: 63, z }, "minecraft:grass_block");
  }
  // Ahead holds leaf litter: the litter itself is used, and the block takes its place.
  sim.overworld.setBlockAt({ x: 0, y: 64, z: -1 }, "minecraft:leaf_litter");
  send({ op: "place", id: "a", block: "dirt" });
  loops(3);
  assert.deepEqual(strip(final("a")), { ev: "bot", id: "a", status: "done", placed: "dirt", at: { x: 0, y: 64, z: -1 } });
  assert.deepEqual(bot.uses.at(-1).loc, { x: 0, y: 64, z: -1 });
  // Leaf litter the game won't replace: the block under it is used next.
  sim.overworld.setBlockAt({ x: 1, y: 64, z: 0 }, "minecraft:leaf_litter");
  bot.refuseOnCover = true;
  send({ op: "place", id: "r", block: "dirt" });
  loops(6);
  assert.deepEqual(strip(final("r")), { ev: "bot", id: "r", status: "done", placed: "dirt", at: { x: 1, y: 64, z: 0 } });
  assert.deepEqual(bot.uses.slice(-2).map((u) => u.loc), [{ x: 1, y: 64, z: 0 }, { x: 1, y: 63, z: 0 }]);
  bot.refuseOnCover = false;
  sim.overworld.setBlockAt({ x: 1, y: 64, z: 0 }, "minecraft:air");
  // The game takes the use on its right and places nothing: it goes to the left.
  bot.placesNothingAt = new Set(["1,64,0"]);
  send({ op: "place", id: "b", block: "dirt" });
  loops(6);
  assert.deepEqual(strip(final("b")), { ev: "bot", id: "b", status: "done", placed: "dirt", at: { x: -1, y: 64, z: 0 } });
  // Nowhere takes: the failure says what was under the last spot it tried.
  bot.placesNothingAt = new Set(["1,64,0", "0,64,1"]);
  send({ op: "place", id: "c", block: "dirt" });
  loops(8);
  assert.deepEqual(strip(final("c")), {
    ev: "bot", id: "c", status: "failed", why: "the game didn't place it", at: { x: 0, y: 64, z: 1 }, tried: 2, under: "grass_block",
  });
});

test("place waits for the protected points, and never places near one", () => {
  const bot = spawn();
  bot.inventory.setItem(3, new ItemStack("minecraft:dirt", 4));
  sim.overworld.setBlockAt({ x: 0, y: 63, z: -1 }, "minecraft:grass_block");
  send({ op: "protect", id: "pr", mode: "replace", center: [0, 0, 0], points: [[1, 64, -6, 0]] });
  send({ op: "place", id: "p0", block: "dirt" });
  assert.deepEqual(last(), { ev: "bot", id: "p0", status: "refused", why: "protected points aren't loaded yet" });
  send({ op: "protect", id: "pr2", mode: "add", points: [], done: true });
  send({ op: "place", id: "p1", block: "dirt" });
  assert.deepEqual(last(), { ev: "bot", id: "p1", status: "refused", why: "that spot is within 8 blocks of a protected point" });
  send({ op: "place", id: "p2", block: "wooden_pickaxe" });
  assert.equal(last().why, "the bot never places wooden_pickaxe");
});

test("place puts a block ahead, and refuses fire, a full spot, and a container it didn't place", () => {
  const bot = spawn();
  protectNone();
  bot.inventory.setItem(3, new ItemStack("minecraft:dirt", 4));
  bot.inventory.setItem(4, new ItemStack("minecraft:tnt", 1));
  sim.overworld.setBlockAt({ x: 0, y: 63, z: -1 }, "minecraft:grass_block");
  send({ op: "place", id: "p", block: "dirt" });
  assert.equal(last().status, "running", JSON.stringify(last()));
  loops(3);
  assert.deepEqual(strip(final("p")), { ev: "bot", id: "p", status: "done", placed: "dirt", at: { x: 0, y: 64, z: -1 } });
  send({ op: "place", id: "p2", block: "dirt" });
  assert.match(last().why, /isn't empty/);
  send({ op: "place", id: "t", block: "tnt" });
  assert.deepEqual(last(), { ev: "bot", id: "t", status: "refused", why: "the bot never places tnt" });
  sim.overworld.setBlockAt({ x: 1, y: 63, z: 0 }, "minecraft:chest");
  send({ op: "place", id: "c", block: "dirt", at: { x: 1, y: 64, z: 0 } });
  assert.match(last().why, /never uses an item on a chest it didn't place/);
  send({ op: "place", id: "a", block: "dirt", at: { x: -1, y: 64, z: 0 } });
  assert.equal(last().why, "nothing solid under that spot");
  send({ op: "place", id: "m", block: "stone" });
  assert.equal(last().why, "no stone in the inventory");
  // A block it placed itself it may build on, whatever it is.
  bot.inventory.setItem(5, new ItemStack("minecraft:chest", 1));
  sim.overworld.setBlockAt({ x: 1, y: 63, z: 0 }, "minecraft:dirt");
  send({ op: "place", id: "pc", block: "chest", at: { x: 1, y: 64, z: 0 } });
  loops(3);
  assert.equal(final("pc").status, "done");
  send({ op: "place", id: "on", block: "dirt", at: { x: 1, y: 65, z: 0 } });
  loops(3);
  assert.equal(final("on").status, "done");
});

test("place goes into ground cover, and past a full spot ahead to the bot's side", () => {
  const bot = spawn();
  protectNone();
  bot.inventory.setItem(3, new ItemStack("minecraft:dirt", 4));
  for (const [x, z] of [[0, -1], [1, 0], [-1, 0], [0, 1]]) sim.overworld.setBlockAt({ x, y: 63, z }, "minecraft:grass_block");
  sim.overworld.setBlockAt({ x: 0, y: 64, z: -1 }, "minecraft:leaf_litter");
  send({ op: "place", id: "l", block: "dirt" });
  loops(3);
  assert.deepEqual(strip(final("l")), { ev: "bot", id: "l", status: "done", placed: "dirt", at: { x: 0, y: 64, z: -1 } });
  // Ahead is full now, so the next goes to the right (east, facing north).
  send({ op: "place", id: "r", block: "dirt" });
  loops(3);
  assert.deepEqual(final("r").at, { x: 1, y: 64, z: 0 });
  // With all four spots full, the answer is the reason for the one ahead.
  for (const [x, z] of [[-1, 0], [0, 1]]) sim.overworld.setBlockAt({ x, y: 64, z }, "minecraft:stone");
  send({ op: "place", id: "f", block: "dirt" });
  assert.match(last().why, /isn't empty/);
  // An explicit spot never falls back.
  send({ op: "place", id: "x", block: "dirt", at: { x: 0, y: 64, z: -1 } });
  assert.match(last().why, /isn't empty/);
});

test("say speaks one cleaned line, at most once every 10 s, and never a command", () => {
  const bot = spawn();
  send({ op: "say", id: "a", text: "§aHello\nfriends" });
  assert.deepEqual(last(), { ev: "bot", id: "a", status: "done", said: "Hello friends" });
  send({ op: "say", id: "b", text: "again" });
  assert.equal(last().status, "failed");
  sim.advance(R.SAY_GAP_TICKS);
  for (const text of ["/op me", " /kill @a", "§r/gamemode 1"]) {
    send({ op: "say", id: "c", text });
    assert.deepEqual(last(), { ev: "bot", id: "c", status: "refused", why: "the bot never sends a command" });
  }
  assert.deepEqual(bot.chats, ["Hello friends"]);
});

test("eat takes the best food, and says when there is none or no need", () => {
  const bot = spawn();
  send({ op: "eat", id: "e0" });
  assert.equal(last().why, "no food");
  bot.inventory.setItem(10, new ItemStack("minecraft:apple", 2));
  bot.inventory.setItem(11, new ItemStack("minecraft:cooked_beef", 1));
  send({ op: "eat", id: "e1" });
  assert.equal(last().why, "not hungry");
  bot.hunger.currentValue = 10;
  send({ op: "eat", id: "e" });
  assert.equal(last().status, "running", JSON.stringify(last()));
  sim.advance(R.EAT_TICKS + 2 * R.LOOP_TICKS);
  assert.deepEqual(strip(final("e")), { ev: "bot", id: "e", status: "done", ate: "cooked_beef", hunger: 18 });
});

test("hunger interrupts a verb, says so, and the bot eats", () => {
  const bot = spawn();
  bot.inventory.setItem(2, new ItemStack("minecraft:bread", 2));
  send({ op: "go_to", id: "g", to: { x: 30, z: 0 } });
  bot.hunger.currentValue = 6;
  loops(1);
  const g = final("g");
  assert.deepEqual(strip(g), { ev: "bot", id: "g", status: "failed", why: "interrupted: hungry, eating", reflex: "eat" });
  assert.deepEqual(last(), { ev: "bot", id: null, status: "reflex", reflex: "eat" });
  send({ op: "go_to", id: "g2", to: { x: 1, z: 0 } });
  assert.equal(last().why, "busy with eat");
  sim.advance(R.EAT_TICKS + 2 * R.LOOP_TICKS);
  assert.ok(of(null).some((l) => l.status === "reflex" && l.result === "done" && l.ate === "bread"));
  assert.equal(bot.hunger.currentValue, 11);
});

test("a creeper within 4 blocks interrupts the verb and the bot steps away", () => {
  const bot = spawn();
  bot.auto = true;
  protectNone();
  send({ op: "collect", id: "c", block: "oak_log", count: 1 });
  sim.overworld.spawnEntity("minecraft:creeper", { x: 2, y: 64, z: 0 });
  loops(1);
  assert.equal(final("c").reflex, "flee");
  assert.match(final("c").why, /a creeper is close/);
  loops(3);
  assert.ok(bot.location.x <= -6, JSON.stringify(bot.location));
  assert.ok(of(null).some((l) => l.reflex === "flee" && l.result === "done"));
});

test("a death ends the verb and blocks the next one, and respawn brings no copy of what dropped", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:oak_log", 4));
  loops(1);
  send({ op: "go_to", id: "g", to: { x: 30, z: 0 } });
  bot.location = { x: 5, y: 64, z: 1 };
  sim.die(bot);
  assert.deepEqual(final("g"), { ev: "bot", id: "g", status: "failed", why: "the bot died", died_at: { x: 5, y: 64, z: 1 } });
  assert.deepEqual(last(), { ev: "bot", id: null, status: "died", at: { x: 5, y: 64, z: 1 }, cause: "fall" });
  assert.equal(world.getDynamicProperty("jb:bot:inv"), undefined); // the drops are on the ground
  bot.inventory.setItem(0, undefined); // the game dropped it all where it died
  send({ op: "go_to", id: "g2", to: { x: 1, z: 0 } });
  assert.equal(last().why, "the bot is dead: respawn it first");
  send({ op: "respawn", id: "r" });
  assert.deepEqual(strip(last()), { ev: "bot", id: "r", status: "done", died_at: { x: 5, y: 64, z: 1 }, restored: 0, drops: 0 });
  sim.flush();
  assert.equal(bot.respawned, 1);
  assert.equal(bot.inventory.getItem(0), undefined);
  send({ op: "respawn", id: "r2" });
  assert.equal(last().why, "the bot isn't dead");
});

test("its head under water, it swims up whatever it's doing", () => {
  const bot = spawn();
  loops(1);
  const ups = () => bot.impulses.filter((v) => v.y > 0).length;
  const before = ups();
  sim.overworld.setBlockAt({ x: 0, y: 65, z: 0 }, "minecraft:water");
  loops(1);
  assert.ok(ups() > before);
  assert.deepEqual(bot.impulses.at(-1), { x: 0, y: R.SWIM_LIFT, z: 0 });
  sim.overworld.setBlockAt({ x: 0, y: 65, z: 0 }, "minecraft:kelp_plant");
  const kelp = ups();
  loops(1);
  assert.ok(ups() > kelp);
  sim.overworld.setBlockAt({ x: 0, y: 65, z: 0 }, "minecraft:air");
  const dry = ups();
  loops(1);
  assert.equal(ups(), dry);
  // Water to a roof of ground over its head: the roof dug through, once at a time, and
  // only with the protected points in hand.
  sim.overworld.setBlockAt({ x: 0, y: 65, z: 0 }, "minecraft:water");
  sim.overworld.setBlockAt({ x: 0, y: 66, z: 0 }, "minecraft:grass_block");
  const dug = () => bot.breaking.filter((l) => l.x === 0 && l.y === 66 && l.z === 0).length;
  loops(2);
  assert.equal(dug(), 0);
  protectNone();
  loops(2);
  assert.equal(dug(), 1);
  // Never a chest, a player's cobblestone, or sand that would fall on it.
  for (const id of ["minecraft:chest", "minecraft:cobblestone", "minecraft:sand"]) {
    sim.overworld.setBlockAt({ x: 0, y: 66, z: 0 }, id);
    sim.advance(R.BREAK_MAX_TICKS);
    const was = dug();
    loops(2);
    assert.equal(dug(), was);
  }
  for (const y of [65, 66]) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, undefined);
});

test("sunk in powder snow, it digs itself out, head first, and pushes up", () => {
  const bot = spawn();
  protectNone();
  loops(1);
  sim.overworld.setBlockAt({ x: 0, y: 64, z: 0 }, "minecraft:powder_snow");
  sim.overworld.setBlockAt({ x: 0, y: 65, z: 0 }, "minecraft:powder_snow");
  const ups = bot.impulses.length;
  loops(1);
  assert.deepEqual(bot.breaking.at(-1), { x: 0, y: 65, z: 0 });
  assert.ok(bot.impulses.length > ups);
  sim.overworld.setBlockAt({ x: 0, y: 65, z: 0 }, undefined);
  loops(1);
  assert.deepEqual(bot.breaking.at(-1), { x: 0, y: 64, z: 0 });
  sim.overworld.setBlockAt({ x: 0, y: 64, z: 0 }, undefined);
  const dug = bot.breaking.length;
  loops(2);
  assert.equal(bot.breaking.length, dug);
});

test("a new world's spawn at the build limit: spawned and respawned on the ground under it", () => {
  const was = world.getDefaultSpawnLocation;
  world.getDefaultSpawnLocation = () => ({ x: 0, y: 320, z: 0 });
  try {
    send({ op: "despawn", id: "d0" });
    // The column unread at first, as a new world's is before the body loads it.
    const real = sim.overworld.getTopmostBlock.bind(sim.overworld);
    sim.overworld.getTopmostBlock = () => undefined;
    const high = spawn();
    sim.overworld.getTopmostBlock = real;
    high.location = { x: 0.5, y: 280, z: 0.5 };
    sim.advance(3);
    assert.equal(high.location.y, 64);
    send({ op: "despawn", id: "d1" });
    const bot = spawn();
    assert.equal(bot.location.y, 64);
    // The game's respawn, with no bed: at the world spawn, high over the ground.
    bot.respawn = function () {
      this.respawned += 1;
      this.location = { x: 0.5, y: 320, z: 0.5 };
      return true;
    };
    sim.die(bot);
    send({ op: "respawn", id: "r" });
    sim.advance(3);
    assert.deepEqual(bot.location, { x: 0.5, y: 64, z: 0.5 });
    // On the ground already (by its bed): left where it stands.
    bot.respawn = function () {
      this.respawned += 1;
      this.location = { x: 3.5, y: 65, z: 0.5 };
      return true;
    };
    let moved = 0;
    const tp = bot.teleport.bind(bot);
    bot.teleport = (l) => {
      moved += 1;
      return tp(l);
    };
    sim.die(bot);
    send({ op: "respawn", id: "r2" });
    sim.advance(3);
    assert.deepEqual([moved, bot.location.y], [0, 65]);
    // Set in a hill (the guess for an unread column, inside it): up onto its top.
    for (let y = 64; y <= 70; y++) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, "minecraft:stone");
    bot.respawn = function () {
      this.respawned += 1;
      this.location = { x: 0.5, y: 64, z: 0.5 };
      return true;
    };
    // Its column unread for the first looks, as a new world's is.
    let unread = 3;
    sim.overworld.getTopmostBlock = (l) => (unread-- > 0 ? undefined : real(l));
    sim.die(bot);
    send({ op: "respawn", id: "r3" });
    sim.advance(3);
    assert.equal(bot.location.y, 64);
    sim.advance(2 * R.SET_DOWN_GAP);
    sim.overworld.getTopmostBlock = real;
    assert.deepEqual(bot.location, { x: 0.5, y: 71, z: 0.5 });
    for (let y = 64; y <= 70; y++) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, undefined);
    // On its bed under a roof: its feet in the bed, its head in the air, left there.
    sim.overworld.setBlockAt({ x: 0, y: 64, z: 0 }, "minecraft:bed");
    sim.overworld.setBlockAt({ x: 0, y: 68, z: 0 }, "minecraft:oak_planks");
    bot.respawn = function () {
      this.respawned += 1;
      this.location = { x: 0.5, y: 64.5625, z: 0.5 };
      return true;
    };
    sim.die(bot);
    send({ op: "respawn", id: "r4" });
    sim.advance(3);
    assert.deepEqual(bot.location, { x: 0.5, y: 64.5625, z: 0.5 });
    sim.overworld.setBlockAt({ x: 0, y: 64, z: 0 }, undefined);
    sim.overworld.setBlockAt({ x: 0, y: 68, z: 0 }, undefined);
    // In a cave's air under a mountain (the guess inside it, trial 73): up onto its top.
    sim.overworld.setBlockAt({ x: 0, y: 63, z: 0 }, "minecraft:stone");
    for (let y = 66; y <= 90; y++) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, "minecraft:stone");
    bot.respawn = function () {
      this.respawned += 1;
      this.location = { x: 0.5, y: 64, z: 0.5 };
      return true;
    };
    sim.die(bot);
    send({ op: "respawn", id: "r5" });
    sim.advance(3);
    assert.deepEqual(bot.location, { x: 0.5, y: 91, z: 0.5 });
    for (let y = 63; y <= 90; y++) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, undefined);
  } finally {
    world.getDefaultSpawnLocation = was;
  }
});

test("with keepInventory on, a death keeps the record, and the body keeps its own things", () => {
  const bot = spawn();
  sim.rules.keepInventory = true;
  try {
    bot.inventory.setItem(0, new ItemStack("minecraft:oak_log", 4));
    loops(1);
    sim.die(bot);
    assert.ok(world.getDynamicProperty("jb:bot:inv"));
    send({ op: "respawn", id: "r" });
    sim.flush();
    assert.equal(bot.inventory.getItem(0).amount, 4); // not 8
  } finally {
    sim.rules.keepInventory = false;
  }
});

test("observe reports the §2 fields, the notable blocks found over a few steps, and fenced names", () => {
  const bot = spawn();
  sim.timeOfDay = 18000;
  bot.health.currentValue = 17;
  bot.inventory.setItem(0, new ItemStack("minecraft:oak_log", 3));
  bot.inventory.setItem(5, new ItemStack("minecraft:oak_log", 2));
  sim.overworld.setBlockAt({ x: 3, y: 64, z: 2 }, "minecraft:oak_log");
  sim.overworld.setBlockAt({ x: -6, y: 60, z: 0 }, "minecraft:iron_ore");
  sim.overworld.entities.push({ id: "minecraft:zombie", loc: { x: 5, y: 64, z: 0 }, nameTag: "Bob" });
  sim.overworld.entities.push({ id: "minecraft:pig", loc: { x: 2, y: 64, z: 0 } });
  const steve = sim.player("Steve\u2028x", "-9");
  steve.location = { x: 10, y: 64, z: 0 };
  loops(R.NOTABLE_KINDS.length);
  send({ op: "observe", id: "o" });
  const l = last();
  assert.equal(l.entity, bot.id);
  assert.deepEqual(l.obs, {
    pos: { x: 0, y: 64, z: 0 }, dim: "overworld", facing: "north", health: 17, hunger: 20,
    time: { tick: 18000, phase: "night" }, held: "oak_log", inv: { oak_log: 5 },
    blocks: { log: [3, 64, 2], iron_ore: [-6, 60, 0] },
    mobs: [{ type: "zombie", d: 5, hostile: true, tag: { untrusted: "Bob" } }, { type: "pig", d: 2, hostile: false }],
    players: [{ name: { untrusted: "Steve x" }, d: 10 }],
  });
});

test("too many protected points are refused whole", () => {
  spawn();
  const chunk = Array.from({ length: 64 }, (_, i) => [i, 64, 0, 0]);
  send({ op: "protect", id: "p0", mode: "replace", center: [0, 0, 0], points: chunk });
  for (let i = 1; i < 8; i++) send({ op: "protect", id: `p${i}`, mode: "add", points: chunk });
  assert.equal(last().protected, 512);
  send({ op: "protect", id: "p8", mode: "add", points: [[0, 64, 0, 0]], done: true });
  assert.deepEqual(last(), { ev: "bot", id: "p8", status: "refused", why: "more than 512 protected points" });
});

test("only the server console drives the bot, and a bad message is refused by id", () => {
  for (const source of ["Block", "Entity", "NPCDialogue"]) {
    send({ op: "spawn", id: "x" }, source);
    assert.deepEqual(last(), { ev: "bot", id: null, status: "refused", why: "only the server console drives the bot" });
    send({ op: "say", id: "y", text: "hi" }, source);
    assert.equal(last().id, null);
  }
  assert.equal(gametest.spawned.length, 0);
  send({ op: "dance", id: "c" });
  assert.deepEqual(last(), { ev: "bot", id: "c", status: "refused", why: "unknown op" });
  send({ op: "go_to", id: "g" });
  assert.equal(last().status, "refused");
  send({ op: "go_to", id: "g2", to: { x: 1, z: 1 } });
  assert.deepEqual(last(), { ev: "bot", id: "g2", status: "failed", why: "no bot" });
  sim.scriptevent("jb:bot", "{not json");
  assert.deepEqual(last(), { ev: "bot", id: null, status: "refused", why: "not JSON" });
  const before = sim.logs.length;
  sim.scriptevent("jb:other", "{}");
  assert.equal(sim.logs.length, before); // another pack's event isn't this pack's to answer
  assert.ok(sim.logs.every((l) => !/[\r\n\u2028\u2029]/.test(l)));
});

test("collect leaves a tall trunk's top and a buried ore, out of reach, and says so", () => {
  const bot = spawn();
  protectNone();
  bot.auto = true;
  for (const y of [64, 65, 66, 67]) sim.overworld.setBlockAt({ x: 5, y, z: 0 }, "minecraft:oak_log");
  send({ op: "collect", id: "c", block: "oak_log", count: 4 });
  loops(40);
  const c = final("c");
  assert.deepEqual([c.status, c.broken, c.outcome], ["done", 3, "no more oak_log in reach within 32 blocks"]);
  assert.equal(sim.overworld.getBlock({ x: 5, y: 67, z: 0 }).typeId, "minecraft:oak_log");
  bot.inventory.setItem(20, new ItemStack("minecraft:stone_pickaxe", 1));
  const ore = { x: 8, y: 64, z: 4 };
  sim.overworld.setBlockAt(ore, "minecraft:iron_ore");
  for (const [dx, dy, dz] of R.FACES) sim.overworld.setBlockAt({ x: ore.x + dx, y: ore.y + dy, z: ore.z + dz }, "minecraft:stone");
  send({ op: "collect", id: "o", block: "iron_ore", count: 1 });
  loops(2);
  assert.deepEqual([final("o").status, final("o").broken], ["failed", 0]);
  assert.match(final("o").outcome, /no more iron_ore in reach/);
});

test("a block the walk ends short of is a failed try and skipped, never walked at forever", () => {
  const bot = spawn();
  protectNone();
  // The path lands it a little low (a dip), out of reach of the block above.
  bot.navigateToLocation = (loc) => {
    bot.navigations.push({ ...loc });
    bot.location = { ...loc, y: loc.y - 1.5 };
    return { isFullPath: true };
  };
  sim.overworld.setBlockAt({ x: 4, y: 66, z: 0 }, "minecraft:oak_log");
  send({ op: "collect", id: "c", block: "oak_log", count: 1 });
  loops(10);
  assert.equal(bot.navigations.length, 1);
  assert.deepEqual([final("c").status, final("c").broken], ["failed", 0]);
});

test("a new set of protected points unloads the old one until its last chunk lands", () => {
  const bot = spawn();
  bot.auto = true;
  protectNone();
  send({ op: "protect", id: "r", mode: "replace", center: [0, 0, 0], points: [[0, 64, 0, 0]] });
  assert.equal(last().loaded, false);
  send({ op: "collect", id: "c", block: "dirt", count: 1 });
  assert.equal(last().why, "protected points aren't loaded yet");
});

test("unreadable hunger reads as null, and the reflex says once that it is off", () => {
  const bot = spawn();
  const real = bot.getComponent.bind(bot);
  bot.getComponent = (name) => (name === "minecraft:player.hunger" ? undefined : real(name));
  bot.inventory.setItem(0, new ItemStack("minecraft:bread", 1));
  loops(3);
  const notices = of(null).filter((l) => l.status === "notice");
  assert.equal(notices.length, 1);
  assert.match(notices[0].why, /hunger is unreadable/);
  send({ op: "observe", id: "o" });
  assert.equal(last().obs.hunger, null);
});

test("a body that went away some other way takes its ticking area with it", () => {
  const bot = spawn();
  loops(1);
  bot.isValid = false;
  loops(1);
  assert.equal(sim.overworld.commands.at(-1), "tickingarea remove jb_bot");
  loops(2);
  // The spawn's six clears and this one: never again once it's gone.
  assert.equal(sim.overworld.commands.filter((c) => c.startsWith("tickingarea remove")).length, 7);
});

test("a collect's chain stays within range of where it began and inside the protected window", () => {
  const bot = spawn();
  bot.auto = true;
  protectNone();
  // 36 is in reach of the bot once it stands by 30, but 36 blocks from where it began.
  for (const x of [10, 20, 30, 36]) sim.overworld.setBlockAt({ x, y: 64, z: 0 }, "minecraft:oak_log");
  send({ op: "collect", id: "c", block: "oak_log", count: 4 });
  loops(120);
  assert.deepEqual([final("c").status, final("c").broken], ["done", 3]);
  assert.equal(sim.overworld.getBlock({ x: 36, y: 64, z: 0 }).typeId, "minecraft:oak_log");
  // A bot standing past the window of the set it has is refused until a fresh one comes.
  send({ op: "protect", id: "p", mode: "replace", center: [-15, 0, 0], points: [], done: true });
  send({ op: "collect", id: "far", block: "oak_log", count: 1 });
  assert.match(last().why, /past the area its protected points were sent for/);
});

test("collect never takes a block past the window the protected set was sent for", () => {
  const bot = spawn();
  bot.auto = true;
  // Sent for x -20: the window reaches x 20, so the log at 25 might sit by a point left out.
  send({ op: "protect", id: "p", mode: "replace", center: [-20, 0, 0], points: [], done: true });
  for (const x of [10, 25]) sim.overworld.setBlockAt({ x, y: 64, z: 0 }, "minecraft:oak_log");
  send({ op: "collect", id: "c", block: "oak_log", count: 2 });
  loops(60);
  assert.deepEqual([final("c").status, final("c").broken], ["done", 1]);
  assert.equal(sim.overworld.getBlock({ x: 25, y: 64, z: 0 }).typeId, "minecraft:oak_log");
  // A set sent for the nether says nothing about the overworld.
  send({ op: "protect", id: "n", mode: "replace", center: [0, 0, 1], points: [], done: true });
  send({ op: "collect", id: "d", block: "oak_log", count: 1 });
  assert.equal(last().status, "refused");
});

test("place refuses a spot past the window the protected set was sent for", () => {
  const bot = spawn();
  bot.inventory.setItem(3, new ItemStack("minecraft:dirt", 4));
  sim.overworld.setBlockAt({ x: 0, y: 63, z: -1 }, "minecraft:grass_block");
  send({ op: "protect", id: "p", mode: "replace", center: [-45, 0, 0], points: [], done: true });
  send({ op: "place", id: "p1", block: "dirt" });
  assert.deepEqual(last(), { ev: "bot", id: "p1", status: "refused", why: "that spot is past the area the protected points were sent for" });
  assert.equal(sim.overworld.getBlock({ x: 0, y: 64, z: -1 }).typeId, "minecraft:air");
});

// ---- B1b: smelt, attack, follow and the defend reflex ---------------------------------

// A furnace the bot placed: its spot is in the record place keeps.
const ownFurnace = (loc = { x: 2, y: 64, z: 0 }) => {
  const f = sim.overworld.placeFurnace(loc);
  world.setDynamicProperty("jb:bot:placed", JSON.stringify([[loc.x, loc.y, loc.z, "minecraft:overworld", "furnace"]]));
  return f;
};

test("smelt uses its own furnace: input and fuel in through the container, the output out", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:raw_iron", 5));
  bot.inventory.setItem(1, new ItemStack("minecraft:coal", 2));
  const f = ownFurnace();
  send({ op: "smelt", id: "sm", item: "raw_iron", count: 3 });
  assert.deepEqual(last(), { ev: "bot", id: "sm", status: "running", verb: "smelt" });
  assert.deepEqual([f.getItem(0).typeId, f.getItem(0).amount, f.getItem(1).typeId, f.getItem(1).amount], ["minecraft:raw_iron", 3, "minecraft:coal", 1]);
  sim.advance(sim.cookTicks + R.LOOP_TICKS);
  // Burning, the block is a lit furnace: still the one the bot placed.
  assert.equal(sim.overworld.getBlock({ x: 2, y: 64, z: 0 }).typeId, "minecraft:lit_furnace");
  sim.advance(2 * sim.cookTicks + R.LOOP_TICKS);
  assert.equal(R.parsePlaced(world.getDynamicProperty("jb:bot:placed")).length, 1);
  const done = final("sm");
  assert.deepEqual(strip(done), {
    ev: "bot", id: "sm", status: "done", outcome: "smelted", item: "raw_iron", output: "iron_ingot", made: 3, fuel: "coal",
  });
  assert.deepEqual([done.obs.inv.iron_ingot, done.obs.inv.raw_iron, done.obs.inv.coal], [3, 2, 1]);
  assert.deepEqual([0, 1, 2].map((i) => f.getItem(i)), [undefined, undefined, undefined]);
});

test("a smelt that runs out of fuel says so, and takes back what didn't cook", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:raw_iron", 5));
  bot.inventory.setItem(1, new ItemStack("minecraft:stick", 2));
  ownFurnace();
  send({ op: "smelt", id: "sm", item: "iron_ingot", count: 5 });
  sim.advance(sim.cookTicks + R.SMELT_STALL_TICKS + 3 * R.LOOP_TICKS);
  const done = final("sm");
  assert.deepEqual([done.status, done.outcome, done.made, done.fuel], ["done", "out of fuel", 1, "stick"]);
  assert.deepEqual([done.obs.inv.iron_ingot, done.obs.inv.raw_iron], [1, 4]);
});

test("a smelt that cooks nothing in 120 s times out, and stop takes the furnace's contents back", () => {
  const bot = spawn();
  const cook = sim.cookTicks;
  sim.cookTicks = 1_000_000;
  try {
    bot.inventory.setItem(0, new ItemStack("minecraft:sand", 4));
    bot.inventory.setItem(1, new ItemStack("minecraft:oak_planks", 8));
    const f = ownFurnace();
    send({ op: "smelt", id: "t", item: "sand", count: 4 });
    sim.advance(R.SMELT_MAX_S * R.TPS + 2 * R.LOOP_TICKS);
    assert.deepEqual([final("t").status, final("t").outcome, final("t").made], ["failed", "timeout", 0]);
    assert.deepEqual([final("t").obs.inv.sand, final("t").obs.inv.oak_planks], [4, 8]);
    send({ op: "smelt", id: "x", item: "sand", count: 2 });
    assert.equal(f.getItem(0).amount, 2);
    send({ op: "stop", id: "st" });
    assert.equal(final("x").why, "stopped");
    assert.equal(f.getItem(0), undefined);
    assert.equal(counts(bot).get("sand"), 4);
  } finally {
    sim.cookTicks = cook;
  }
});

const counts = (b) => {
  const out = new Map();
  for (let i = 0; i < b.inventory.size; i++) {
    const it = b.inventory.getItem(i);
    if (it) out.set(it.typeId.replace("minecraft:", ""), (out.get(it.typeId.replace("minecraft:", "")) ?? 0) + it.amount);
  }
  return out;
};

test("smelt opens only a furnace it placed, and says what is missing", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:raw_iron", 2));
  send({ op: "smelt", id: "n", item: "raw_iron", count: 1 });
  assert.equal(last().why, "no fuel: coal, charcoal, planks, logs or sticks");
  bot.inventory.setItem(1, new ItemStack("minecraft:coal", 1));
  // A player's furnace, right next to the bot: never opened.
  const theirs = sim.overworld.placeFurnace({ x: 1, y: 64, z: 0 });
  send({ op: "smelt", id: "p", item: "raw_iron", count: 1 });
  assert.equal(last().why, "needs a furnace it placed within 4 blocks");
  assert.equal(theirs.getItem(0), undefined);
  send({ op: "smelt", id: "m", item: "raw_iron", count: 3 });
  assert.equal(last().why, "missing 3 raw_iron (has 2)");
  send({ op: "smelt", id: "u", item: "diamond", count: 1 });
  assert.equal(last().why, "no smelting recipe for diamond");
  // A furnace block whose container a script can't reach on this build.
  sim.overworld.setBlockAt({ x: -2, y: 64, z: 0 }, "minecraft:furnace");
  world.setDynamicProperty("jb:bot:placed", JSON.stringify([[-2, 64, 0, "minecraft:overworld", "furnace"]]));
  send({ op: "smelt", id: "c", item: "raw_iron", count: 1 });
  assert.deepEqual(last(), { ev: "bot", id: "c", status: "failed", why: "the furnace's container can't be reached from a script on this server" });
});

test("a furnace the bot placed with place is the one smelt uses", () => {
  const bot = spawn();
  protectNone();
  bot.inventory.setItem(3, new ItemStack("minecraft:furnace", 1));
  bot.inventory.setItem(4, new ItemStack("minecraft:beef", 1));
  bot.inventory.setItem(5, new ItemStack("minecraft:coal", 1));
  sim.overworld.setBlockAt({ x: 0, y: 63, z: -1 }, "minecraft:grass_block");
  // The fake places a plain block: the game's furnace comes with its container.
  const realUse = bot.useItemInSlotOnBlock.bind(bot);
  bot.useItemInSlotOnBlock = (slot, loc, face) => {
    const ok = realUse(slot, loc, face);
    sim.overworld.placeFurnace({ x: loc.x, y: loc.y + 1, z: loc.z });
    return ok;
  };
  send({ op: "place", id: "p", block: "furnace" });
  loops(3);
  assert.equal(final("p").status, "done");
  send({ op: "smelt", id: "sm", item: "beef", count: 1 });
  sim.advance(sim.cookTicks + 2 * R.LOOP_TICKS);
  assert.equal(final("sm").obs.inv.cooked_beef, 1);
});

test("attack chases the nearest listed mob with its best weapon until it is dead", () => {
  const bot = spawn();
  bot.auto = true;
  bot.inventory.setItem(12, new ItemStack("minecraft:wooden_sword", 1));
  bot.inventory.setItem(13, new ItemStack("minecraft:stone_axe", 1));
  const far = sim.overworld.spawnMob("minecraft:zombie", { x: 14, y: 64, z: 0 });
  const near = sim.overworld.spawnMob("minecraft:zombie", { x: 9, y: 64, z: 0 });
  // Nearer still, but named, so never the target.
  sim.overworld.spawnMob("minecraft:zombie", { x: 4, y: 64, z: 0 }, { nameTag: "Bob" });
  send({ op: "attack", id: "a", mob: "zombie" });
  assert.deepEqual(last(), { ev: "bot", id: "a", status: "running", verb: "attack" });
  loops(12);
  assert.deepEqual(strip(final("a")), { ev: "bot", id: "a", status: "done", outcome: "killed", mob: "zombie", hits: 3 });
  assert.equal(near.dead, true);
  assert.equal(far.dead, undefined);
  assert.equal(bot.inventory.getItem(bot.selectedSlotIndex).typeId, "minecraft:wooden_sword");
  assert.ok(bot.navigations.some((n) => n.entity === near.uid));
});

test("attack refuses what isn't a listed hostile mob, and a creeper without a sword", () => {
  const bot = spawn();
  sim.overworld.spawnMob("minecraft:villager_v2", { x: 3, y: 64, z: 0 });
  sim.overworld.spawnMob("minecraft:creeper", { x: 10, y: 64, z: 0 });
  sim.overworld.spawnMob("minecraft:wolf", { x: 3, y: 64, z: 1 }, { tamed: true });
  for (const [mob, why] of [
    ["villager_v2", "the bot never attacks a villager"], ["player", "the bot never attacks a player"],
    ["wolf", "wolf isn't a hostile mob on the bot's list"], ["creeper", "the bot attacks a creeper only with a sword"],
  ]) {
    send({ op: "attack", id: "r", mob });
    assert.deepEqual(last(), { ev: "bot", id: "r", status: "refused", why });
  }
  send({ op: "attack", id: "n", mob: "skeleton" });
  assert.deepEqual(last(), { ev: "bot", id: "n", status: "failed", why: "no skeleton the bot may attack within 16 blocks" });
  sim.overworld.spawnMob("minecraft:skeleton", { x: 3, y: 64, z: 0 }, { tamed: true });
  send({ op: "attack", id: "t", mob: "skeleton" });
  assert.equal(last().status, "failed");
  bot.health.currentValue = 5;
  sim.overworld.spawnMob("minecraft:zombie", { x: 3, y: 64, z: 0 });
  send({ op: "attack", id: "h", mob: "zombie" });
  assert.equal(last().why, "the bot's health is under 6");
});

test("a fight ends at low health, when the mob is lost, after 30 s, or once it is named", () => {
  const bot = spawn();
  const z = sim.overworld.spawnMob("minecraft:zombie", { x: 2, y: 64, z: 0 }, { health: 1000 });
  send({ op: "attack", id: "h", mob: "zombie" });
  loops(1);
  bot.health.currentValue = 5;
  loops(1);
  assert.deepEqual([final("h").status, final("h").outcome], ["failed", "health low"]);
  bot.health.currentValue = 20;
  send({ op: "attack", id: "l", mob: "zombie" });
  z.loc = { x: 30, y: 64, z: 0 };
  loops(1);
  assert.equal(final("l").outcome, "lost");
  z.loc = { x: 10, y: 64, z: 0 };
  send({ op: "attack", id: "t", mob: "zombie" });
  sim.advance(R.ATTACK_MAX_S * R.TPS + R.LOOP_TICKS);
  assert.deepEqual([final("t").status, final("t").outcome], ["failed", "timeout"]);
  send({ op: "attack", id: "n", mob: "zombie" });
  z.nameTag = "Rex";
  loops(1);
  assert.equal(final("n").outcome, "the bot never attacks a mob with a name tag");
});

test("with a sword the bot fights a creeper, and the creeper reflex leaves that fight alone", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_sword", 1));
  const c = sim.overworld.spawnMob("minecraft:creeper", { x: 2, y: 64, z: 0 });
  send({ op: "attack", id: "c", mob: "creeper" });
  loops(8);
  assert.equal(final("c").outcome, "killed");
  assert.equal(c.dead, true);
  assert.ok(!of(null).some((l) => l.reflex === "flee"));
});

test("a creeper close by with a sword in the pack: hit, backed off from, and killed", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_sword", 1));
  const c = sim.overworld.spawnMob("minecraft:creeper", { x: 2, y: 64, z: 0 });
  loops(1);
  assert.ok(of(null).some((l) => l.reflex === "strike"));
  assert.equal(bot.attacks, 1);
  // Backed off after the hit, not straight in again.
  const after = bot.attacks;
  loops(1);
  assert.equal(bot.attacks, after);
  for (let i = 0; i < 40 && !c.dead; i++) {
    c.loc = { x: bot.location.x + 2, y: 64, z: bot.location.z };
    loops(1);
  }
  assert.equal(c.dead, true);
  loops(1);
  assert.ok(!of(null).some((l) => l.reflex === "flee"));
  const end = of(null).find((l) => l.reflex === "strike" && l.result);
  assert.deepEqual([end.result, end.outcome], ["done", "killed"]);
});

test("a strike hurt under its health, or that can't reach the creeper, gives way to a flee", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_sword", 1));
  const c = sim.overworld.spawnMob("minecraft:creeper", { x: 2, y: 64, z: 0 });
  c.health = 100;
  loops(1);
  bot.getComponent("minecraft:health").currentValue = 12;
  loops(1);
  const end = of(null).find((l) => l.reflex === "strike" && l.result);
  assert.deepEqual([end.result, end.outcome], ["failed", "health low"]);
  loops(1);
  assert.ok(of(null).some((l) => l.reflex === "flee"));
});

test("a strike that times out is quieted: the next is a flee", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_sword", 1));
  // The last test's strike ended failed: its quiet runs out first.
  sim.advance(R.REFLEX_QUIET_TICKS + R.LOOP_TICKS);
  const c = sim.overworld.spawnMob("minecraft:creeper", { x: 2, y: 64, z: 0 });
  c.health = 1000;
  sim.advance(R.ATTACK_MAX_S * R.TPS + 3 * R.LOOP_TICKS);
  const end = of(null).find((l) => l.reflex === "strike" && l.result);
  assert.deepEqual([end.result, end.outcome], ["failed", "timeout"]);
  c.loc = { x: bot.location.x + 2, y: bot.location.y, z: bot.location.z };
  loops(1);
  assert.ok(of(null).some((l) => l.reflex === "flee"));
});

test("a creeper by its own bed is fled from, sword or not: a blast there takes the bed", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_sword", 1));
  sim.advance(R.REFLEX_QUIET_TICKS + R.LOOP_TICKS);
  const at = { x: 3, y: 64, z: 0 };
  sim.overworld.setBlockAt(at, "minecraft:bed");
  ownBlocks([at, "bed"]);
  sim.overworld.spawnMob("minecraft:creeper", { x: -2, y: 64, z: 0 });
  loops(1);
  assert.ok(of(null).some((l) => l.reflex === "flee"));
  assert.ok(!of(null).some((l) => l.reflex === "strike"));
});

test("a creeper close by with a sword but hurt: fled, not fought", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_sword", 1));
  bot.getComponent("minecraft:health").currentValue = 10;
  sim.overworld.spawnMob("minecraft:creeper", { x: 2, y: 64, z: 0 });
  loops(1);
  assert.ok(of(null).some((l) => l.reflex === "flee"));
  assert.ok(!of(null).some((l) => l.reflex === "strike"));
});

test("follow stays within 3 blocks of a real player, and ends when they leave", () => {
  const bot = spawn();
  bot.auto = true;
  const alex = sim.player("Alex", "-31");
  alex.location = { x: 12, y: 64, z: 0 };
  send({ op: "follow", id: "f", player: "Nobody" });
  assert.deepEqual(last(), { ev: "bot", id: "f", status: "failed", why: "that player isn't online" });
  // The bot is listed among the players too, and is never followed.
  send({ op: "follow", id: "b", player: "JB_Bot" });
  assert.equal(last().status, "failed");
  send({ op: "follow", id: "f2", player: "alex" });
  assert.deepEqual(last(), { ev: "bot", id: "f2", status: "running", verb: "follow" });
  loops(2);
  assert.ok(R.dist(bot.location, alex.location) <= R.FOLLOW_NEAR, JSON.stringify(bot.location));
  const navs = bot.navigations.length;
  loops(4);
  assert.equal(bot.navigations.length, navs); // close enough: no new walk
  alex.location = { x: 30, y: 64, z: 5 };
  loops(5);
  assert.ok(R.dist(bot.location, alex.location) <= R.FOLLOW_NEAR);
  sim.leave(alex);
  loops(1);
  assert.deepEqual(strip(final("f2")), { ev: "bot", id: "f2", status: "done", outcome: "the player left", at: at(bot) });
});

const at = (b) => ({ ...b.location });

test("follow ends after 5 minutes, and on stop", () => {
  const bot = spawn();
  bot.auto = true;
  const sam = sim.player("Sam", "-32");
  sam.location = { x: 2, y: 64, z: 0 };
  try {
    send({ op: "follow", id: "f", player: "Sam" });
    sim.advance(R.FOLLOW_MAX_S * R.TPS + R.LOOP_TICKS);
    assert.deepEqual([final("f").status, final("f").outcome], ["done", "timeout"]);
    send({ op: "follow", id: "g", player: "Sam" });
    send({ op: "stop", id: "s" });
    assert.equal(final("g").why, "stopped");
  } finally {
    sim.leave(sam);
  }
});

test("a zombie that hurts an armed, healthy bot is fought back, cutting into the verb", () => {
  const bot = spawn();
  bot.inventory.setItem(20, new ItemStack("minecraft:wooden_sword", 1));
  const z = sim.overworld.spawnMob("minecraft:zombie", { x: 2, y: 64, z: 0 });
  send({ op: "go_to", id: "g", to: { x: 30, z: 0 } });
  sim.hurt(bot, sim.overworld.handle(z));
  loops(1);
  assert.deepEqual(strip(final("g")), {
    ev: "bot", id: "g", status: "failed", why: "interrupted: a zombie hurt the bot, fighting back", reflex: "defend",
  });
  loops(6);
  assert.equal(z.dead, true);
  assert.ok(of(null).some((l) => l.reflex === "defend" && l.result === "done" && l.outcome === "killed"));
});

test("a shooter that hurt it from past sword reach, or fled a fight, holes the routine up", () => {
  const bot = spawn();
  bot.inventory.setItem(20, new ItemStack("minecraft:wooden_sword", 1));
  bot.health.currentValue = 10;
  // By day, when a hole is a rest.
  sim.timeOfDay = 5000;
  // Shot from 12 off: no fight starts, but the routine's next step is a hole out of range.
  const sk = sim.overworld.spawnMob("minecraft:skeleton", { x: 12, y: 64, z: 0 });
  send({ op: "plan", id: "p0", fresh: true });
  assert.equal(final("p0").step.verb, "shear");
  sim.hurt(bot, sim.overworld.handle(sk));
  loops(1);
  assert.ok(!of(null).some((l) => l.status === "reflex"));
  send({ op: "plan", id: "p1", fresh: true });
  assert.deepEqual([final("p1").step.verb, final("p1").step.why], ["hole_up", "shot at and hurt: a hole where it is, out of the arrows, to heal"]);
  // One close enough to fight, that then gets away from the fight: the same.
  sim.advance(R.HURT_TICKS + R.LOOP_TICKS);
  sk.loc = { x: 2, y: 64, z: 0 };
  sim.hurt(bot, sim.overworld.handle(sk));
  loops(1);
  assert.equal(of(null).filter((l) => l.status === "reflex" && !l.result).at(-1).reflex, "defend");
  send({ op: "plan", id: "p2", fresh: true });
  assert.equal(final("p2").step.verb, "wait");
  sk.loc = { x: 2 + R.ATTACK_LOST + 4, y: 64, z: 0 };
  loops(2);
  assert.ok(of(null).some((l) => l.reflex === "defend" && l.result === "failed" && l.outcome === "lost"));
  send({ op: "plan", id: "p3", fresh: true });
  assert.equal(final("p3").step.verb, "hole_up");
  // A shot long past (a verb ran on meanwhile) is no reason for a hole now.
  sim.advance(R.SHOT_FRESH_TICKS + R.LOOP_TICKS);
  send({ op: "plan", id: "p4", fresh: true });
  assert.notEqual(final("p4").step.verb, "hole_up");
});

test("under rock an unarmed bot fights back with its pickaxe, as a tunnel is no way away", () => {
  const bot = spawn();
  // Its spawn's set-down done first: a new body this deep is lifted out of the cave.
  sim.advance(3);
  bot.inventory.setItem(3, new ItemStack("minecraft:stone_pickaxe", 1));
  bot.location = { x: 0, y: 40, z: 0 };
  sim.overworld.setBlockAt({ x: 0, y: 43, z: 0 }, "minecraft:deepslate");
  const z = sim.overworld.spawnMob("minecraft:zombie", { x: 2, y: 40, z: 0 });
  sim.hurt(bot, sim.overworld.handle(z));
  loops(1);
  assert.equal(of(null).filter((l) => l.status === "reflex" && !l.result).at(-1).reflex, "defend");
  assert.equal(bot.selectedSlotIndex, 3);
  for (let i = 0; i < 60 && !z.dead; i++) loops(1);
  assert.equal(z.dead, true);
  // Under its own roof the way off is open: from one that shoots, away, as before.
  bot.location = { x: 0, y: 64, z: 0 };
  bot.inventory.setItem(3, undefined);
  sim.overworld.setBlockAt({ x: 0, y: 66, z: 0 }, "minecraft:oak_planks");
  const z2 = sim.overworld.spawnMob("minecraft:skeleton", { x: 2, y: 64, z: 0 });
  sim.hurt(bot, sim.overworld.handle(z2));
  loops(2);
  assert.equal(of(null).filter((l) => l.status === "reflex" && !l.result).at(-1).reflex, "retreat");
});

test("on open ground an unarmed bot fights a zombie with its pickaxe, as it can't outrun one", () => {
  const bot = spawn();
  bot.inventory.setItem(3, new ItemStack("minecraft:stone_pickaxe", 1));
  const z = sim.overworld.spawnMob("minecraft:zombie", { x: 2, y: 64, z: 0 });
  sim.hurt(bot, sim.overworld.handle(z));
  loops(1);
  assert.equal(of(null).filter((l) => l.status === "reflex" && !l.result).at(-1).reflex, "defend");
  for (let i = 0; i < 60 && !z.dead; i++) loops(1);
  assert.equal(z.dead, true);
});

test("an unarmed, hurt or named attacker is fled instead, idle or not, and a far one is no reason", () => {
  const bot = spawn();
  bot.auto = true;
  const z = sim.overworld.spawnMob("minecraft:skeleton", { x: 2, y: 64, z: 0 });
  sim.hurt(bot, sim.overworld.handle(z));
  loops(1);
  assert.ok(of(null).some((l) => l.status === "reflex" && l.reflex === "retreat" && !l.result));
  loops(3);
  assert.ok(bot.location.x <= -5, JSON.stringify(bot.location));
  assert.equal(z.dead, undefined);
  // Armed but at 8 health: away again.
  bot.location = { x: 0, y: 64, z: 0 };
  bot.inventory.setItem(0, new ItemStack("minecraft:iron_sword", 1));
  bot.health.currentValue = 8;
  sim.hurt(bot, sim.overworld.handle(z));
  loops(1);
  assert.equal(of(null).filter((l) => l.status === "reflex" && !l.result).at(-1).reflex, "retreat");
  loops(3);
  // A named one is never fought, whatever the bot holds.
  bot.health.currentValue = 20;
  bot.location = { x: 0, y: 64, z: 0 };
  const named = sim.overworld.spawnMob("minecraft:zombie", { x: 1, y: 64, z: 1 }, { nameTag: "Pet" });
  sim.hurt(bot, sim.overworld.handle(named));
  loops(1);
  assert.equal(of(null).filter((l) => l.status === "reflex" && !l.result).at(-1).reflex, "retreat");
  assert.equal(named.dead, undefined);
  loops(3);
  // A hit from farther than 3 blocks (an arrow, a mob knocked back) starts nothing.
  const far = sim.overworld.spawnMob("minecraft:zombie", { x: 0, y: 64, z: 6 });
  bot.location = { x: 0, y: 64, z: 0 };
  const n = lines().length;
  sim.hurt(bot, sim.overworld.handle(far));
  loops(1);
  assert.ok(!lines().slice(n).some((l) => l.status === "reflex"));
  // Nor does that hit once 2 s have passed, though the zombie has come close.
  sim.advance(R.HURT_TICKS);
  far.loc = { x: 0, y: 64, z: 2 };
  loops(1);
  assert.ok(!lines().slice(n).some((l) => l.status === "reflex"));
});

// ---- B1b review: the placed record, long smelts, a full inventory, kills, quiet kinds --

test("smelt never opens a furnace on a spot recorded in another dimension, as another block, or before B1b", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:raw_iron", 2));
  bot.inventory.setItem(1, new ItemStack("minecraft:coal", 1));
  const theirs = sim.overworld.placeFurnace({ x: 2, y: 64, z: 0 });
  const tries = [
    [[2, 64, 0]],
    [[2, 64, 0, "minecraft:nether", "furnace"]],
    [[2, 64, 0, "minecraft:overworld", "chest"]],
  ];
  for (const record of tries) {
    world.setDynamicProperty("jb:bot:placed", JSON.stringify(record));
    send({ op: "smelt", id: "x", item: "raw_iron", count: 1 });
    assert.equal(last().why, "needs a furnace it placed within 4 blocks", JSON.stringify(record));
    assert.equal(theirs.getItem(0), undefined);
  }
  // The chest spot now holds a furnace, so it was dropped for good; the nether one stays.
  world.setDynamicProperty("jb:bot:placed", JSON.stringify([...tries[1], ...tries[2]]));
  send({ op: "smelt", id: "y", item: "raw_iron", count: 1 });
  assert.deepEqual(JSON.parse(world.getDynamicProperty("jb:bot:placed")), tries[1]);
});

test("a placed spot whose block went is dropped, and so is one the bot collected back", () => {
  const bot = spawn();
  protectNone();
  bot.inventory.setItem(3, new ItemStack("minecraft:dirt", 1));
  sim.overworld.setBlockAt({ x: 0, y: 63, z: -1 }, "minecraft:grass_block");
  send({ op: "place", id: "p", block: "dirt" });
  loops(3);
  assert.deepEqual(JSON.parse(world.getDynamicProperty("jb:bot:placed")), [[0, 64, -1, "minecraft:overworld", "dirt"]]);
  bot.auto = true;
  send({ op: "collect", id: "c", block: "dirt", count: 1 });
  loops(10);
  assert.equal(final("c").broken, 1);
  assert.deepEqual(JSON.parse(world.getDynamicProperty("jb:bot:placed")), []);
  // A furnace a player broke: gone from the record at the next read.
  ownFurnace({ x: 2, y: 64, z: 0 });
  sim.overworld.setBlockAt({ x: 2, y: 64, z: 0 }, undefined);
  bot.inventory.setItem(0, new ItemStack("minecraft:raw_iron", 1));
  bot.inventory.setItem(1, new ItemStack("minecraft:coal", 1));
  send({ op: "smelt", id: "s2", item: "raw_iron", count: 1 });
  assert.deepEqual(JSON.parse(world.getDynamicProperty("jb:bot:placed")), []);
});

test("a smelt of more than 12 items has the time to finish", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:raw_iron", 20));
  bot.inventory.setItem(1, new ItemStack("minecraft:coal", 3));
  ownFurnace();
  send({ op: "smelt", id: "sm", item: "raw_iron", count: 20 });
  sim.advance(20 * sim.cookTicks + 2 * R.LOOP_TICKS);
  assert.deepEqual([final("sm").status, final("sm").outcome, final("sm").made], ["done", "smelted", 20]);
});

test("a smelt whose output can't fit in the inventory fails, never 'smelted' with nothing", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:raw_iron", 5));
  bot.inventory.setItem(1, new ItemStack("minecraft:coal", 2));
  for (let i = 2; i < bot.inventory.size; i++) bot.inventory.setItem(i, new ItemStack("minecraft:dirt", 64));
  const f = ownFurnace();
  send({ op: "smelt", id: "sm", item: "raw_iron", count: 3 });
  sim.advance(3 * sim.cookTicks + 2 * R.LOOP_TICKS);
  assert.deepEqual([final("sm").status, final("sm").outcome, final("sm").made], ["failed", "inventory full; output left in the furnace", 0]);
  assert.equal(f.getItem(2).amount, 3);
});

test("a target that despawns is lost, not killed", () => {
  spawn();
  const z = sim.overworld.spawnMob("minecraft:zombie", { x: 8, y: 64, z: 0 });
  send({ op: "attack", id: "a", mob: "zombie" });
  loops(1);
  sim.overworld.entities = sim.overworld.entities.filter((e) => e !== z);
  loops(1);
  assert.deepEqual([final("a").status, final("a").outcome], ["failed", "lost"]);
});

test("one reflex that can't start never mutes the others", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:bread", 1));
  // Hungry to the reflex, full to the eat that follows: the eat fails and is quieted.
  let reads = 0;
  const real = bot.getComponent.bind(bot);
  bot.getComponent = (name) => (name === "minecraft:player.hunger" ? { currentValue: reads++ % 2 ? 20 : 5 } : real(name));
  loops(1);
  assert.ok(!of(null).some((l) => l.status === "reflex"));
  sim.overworld.spawnEntity("minecraft:creeper", { x: 2, y: 64, z: 0 });
  loops(1);
  assert.ok(of(null).some((l) => l.status === "reflex" && l.reflex === "flee"));
});

// ---- B1b re-review: a break or a blast takes a spot off the record at once ------------

test("a player breaking the bot's furnace takes it off the record, so their own there is never opened", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:raw_iron", 2));
  bot.inventory.setItem(1, new ItemStack("minecraft:coal", 1));
  const spot = { x: 2, y: 64, z: 0 };
  ownFurnace(spot);
  const steve = sim.player("Breaker", "-41");
  try {
    // Broken and rebuilt between two reads: the same kind of block stands there again.
    sim.breakBlock({ block: sim.overworld.getBlock(spot), dimension: sim.overworld, player: steve });
    const theirs = sim.overworld.placeFurnace(spot);
    assert.deepEqual(JSON.parse(world.getDynamicProperty("jb:bot:placed")), []);
    send({ op: "smelt", id: "x", item: "raw_iron", count: 1 });
    assert.equal(last().why, "needs a furnace it placed within 4 blocks");
    assert.equal(theirs.getItem(0), undefined);
    // A break in another dimension at the same spot leaves the record alone.
    ownFurnace(spot);
    sim.breakBlock({ block: sim.overworld.getBlock(spot), dimension: new Dimension("minecraft:nether"), player: steve });
    assert.equal(JSON.parse(world.getDynamicProperty("jb:bot:placed")).length, 1);
  } finally {
    sim.leave(steve);
  }
});

test("a blast takes the spots it hit off the record, and a running smelt stops on it", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:raw_iron", 3));
  bot.inventory.setItem(1, new ItemStack("minecraft:coal", 1));
  const spot = { x: 2, y: 64, z: 0 };
  const f = ownFurnace(spot);
  send({ op: "smelt", id: "sm", item: "raw_iron", count: 3 });
  sim.advance(sim.cookTicks + R.LOOP_TICKS);
  sim.explode(sim.overworld, [spot, { x: 9, y: 64, z: 9 }]);
  loops(1);
  // One ingot was out: done with it, and nothing more is taken from that spot.
  assert.deepEqual([final("sm").status, final("sm").outcome, final("sm").made], ["done", "the furnace is gone", 1]);
  assert.equal(f.getItem(0).amount, 2);
});

test("collect's walk has no direct move", () => {
  const bot = direct();
  protectNone();
  sim.overworld.setBlockAt({ x: 6, y: 64, z: 0 }, "minecraft:oak_log");
  send({ op: "collect", id: "c", block: "oak_log", count: 1 });
  loops(10);
  assert.equal(bot.moves.length, 0);
  assert.equal(final("c").status, "failed");
});

// §B1c: a strip mine on the plain ground (grass down to 63), with the points just sent.
const mine = (args = {}) => {
  const bot = spawn();
  sim.overworld.solidGround = true;
  bot.straight = true;
  protectNone();
  send({ op: "strip_mine", id: "m", dir: "east", down: 2, length: 3, branch_every: 0, branch_len: 0, ...args });
  return bot;
};

test("a strip mine digs its stair and tunnel block by block, notes ores, and walks back", () => {
  sim.overworld.setBlockAt({ x: 3, y: 61, z: -1 }, "minecraft:iron_ore");
  const bot = mine();
  for (let i = 0; i < 80 && !final("m"); i++) loops(1);
  const got = final("m");
  assert.equal(got.status, "done", JSON.stringify(got));
  assert.equal(got.outcome, "finished");
  // 1 + 2 on the stair (air above the ground is passed over), 2 a tunnel block.
  assert.equal(got.broken, 9);
  assert.deepEqual(got.ores, [{ block: "iron_ore", at: { x: 3, y: 61, z: -1 } }]);
  assert.equal(sim.overworld.getBlock({ x: 4, y: 63, z: -1 }).typeId, "minecraft:air");
  // Back where it began.
  assert.deepEqual([Math.floor(bot.location.x), bot.location.y, Math.floor(bot.location.z)], [0, 64, 0]);
});

test("a strip mine stops and comes back at water, a build, a cave or a protected point", () => {
  const cases = [
    ["water", () => sim.overworld.setBlockAt({ x: 2, y: 61, z: -1 }, "minecraft:water"), /water/],
    ["build", () => sim.overworld.setBlockAt({ x: 3, y: 62, z: -1 }, "minecraft:cobblestone"), /digs only/],
    ["cave", () => sim.overworld.setBlockAt({ x: 3, y: 61, z: -1 }, "minecraft:air"), /cave/],
  ];
  for (const [name, set, why] of cases) {
    set();
    mine();
    for (let i = 0; i < 80 && !final("m"); i++) loops(1);
    assert.equal(final("m").status, "done", name);
    assert.match(final("m").outcome, why, name);
    send({ op: "despawn", id: "d" });
    sim.overworld = new Dimension();
    sim.logs.length = 0;
  }
  const bot = spawn();
  sim.overworld.solidGround = true;
  send({ op: "protect", id: "pp", mode: "replace", center: [0, 0, 0], points: [[4, 62, -1, 0]], done: true });
  send({ op: "strip_mine", id: "m", dir: "east", down: 2, length: 3, branch_every: 0, branch_len: 0 });
  bot.straight = true;
  for (let i = 0; i < 80 && !final("m"); i++) loops(1);
  assert.match(final("m").outcome, /protected point/);
});

test("a strip mine needs points sent for it, and stop ends it", () => {
  const bot = spawn();
  sim.overworld.solidGround = true;
  send({ op: "strip_mine", id: "m", dir: "east", down: 2, length: 3, branch_every: 0, branch_len: 0 });
  assert.equal(final("m").status, "refused");
  protectNone();
  send({ op: "strip_mine", id: "m2", dir: "east", down: 2, length: 3, branch_every: 0, branch_len: 0 });
  loops(1);
  const stopped = bot.stopped;
  send({ op: "stop", id: "st" });
  assert.ok(bot.stopped > stopped);
  assert.match(final("m2").why, /stopped/);
});

test("a mine a reflex cuts short keeps its stair out, and leave_mine climbs it", () => {
  const bot = mine({ length: 6 });
  // Down the stair (two below the grass) and a step into the tunnel.
  for (let i = 0; i < 80 && bot.location.y > 62.5; i++) loops(1);
  loops(2);
  assert.equal(bot.location.y, 62, JSON.stringify(bot.location));
  sim.overworld.spawnEntity("minecraft:creeper", { x: bot.location.x + 2, y: bot.location.y, z: bot.location.z });
  loops(1);
  const cut = final("m");
  assert.match(cut.why, /^interrupted:/);
  assert.equal(cut.way_out, true);
  assert.ok(cut.broken > 0, JSON.stringify(cut));
  sim.overworld.entities.length = 0;
  for (let i = 0; i < 40 && !of(null).some((l) => l.reflex === "flee" && l.result); i++) loops(1);
  send({ op: "leave_mine", id: "out" });
  for (let i = 0; i < 80 && !final("out"); i++) loops(1);
  assert.deepEqual([final("out").status, final("out").outcome], ["done", "out"], JSON.stringify(final("out")));
  assert.deepEqual([Math.floor(bot.location.x), bot.location.y, Math.floor(bot.location.z)], [0, 64, 0]);
  // Out once: there's no way out left to walk.
  send({ op: "leave_mine", id: "again" });
  assert.equal(final("again").status, "failed");
});

test("a mine that ends on its own, or a new body, leaves no way out", () => {
  mine();
  for (let i = 0; i < 80 && !final("m"); i++) loops(1);
  assert.equal(final("m").status, "done");
  send({ op: "leave_mine", id: "l" });
  assert.equal(final("l").status, "failed");
  send({ op: "despawn", id: "d0" });
  sim.logs.length = 0;
  const bot = mine({ length: 6 });
  for (let i = 0; i < 80 && bot.location.y > 62.5; i++) loops(1);
  send({ op: "stop", id: "st" });
  assert.equal(final("m").way_out, true);
  send({ op: "despawn", id: "d" });
  spawn();
  send({ op: "leave_mine", id: "l2" });
  assert.equal(final("l2").status, "failed");
});

test("plan finds a homeless bot with a bed open ground, under no canopy", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:white_bed", 1));
  // Leaves over the start: the spot is clear of them.
  for (let x = -6; x <= 6; x++) for (let z = -6; z <= 6; z++) sim.overworld.setBlockAt({ x, y: 70, z }, "minecraft:oak_leaves");
  send({ op: "plan", id: "h", fresh: true });
  const s = final("h").step;
  assert.equal(s.verb, "go_to");
  assert.equal(Math.max(Math.abs(Math.floor(s.args.x)), Math.abs(Math.floor(s.args.z))), 11);
  assert.equal(s.args.y, 64);
});

// §B2b: the routine's policy in the pack (routine.js), asked step by step.
test("plan answers the routine's next step, learned from the pack's own answers", () => {
  const bot = spawn();
  send({ op: "plan", id: "p0", fresh: true });
  // No home and no bed: out for a sheep's wool.
  assert.deepEqual(final("p0").step, { verb: "shear", args: {}, why: "" });
  send({ op: "shear", id: "s0" });
  sim.die(bot);
  send({ op: "plan", id: "p1", fresh: true });
  assert.equal(final("p1").step.verb, "respawn");
  send({ op: "respawn", id: "rs" });
  send({ op: "plan", id: "p2" });
  assert.equal(final("p2").tally.deaths, 1);
  send({ op: "shear", id: "s2" });
  // A step the pack never answered is learned as failed, with the backend's why.
  sim.die(bot);
  send({ op: "plan", id: "p3" });
  assert.equal(final("p3").step.verb, "respawn");
  send({ op: "plan", id: "p4", blip: "the sidecar didn't answer" });
  assert.deepEqual([final("p4").step.verb, final("p4").tally.deaths], ["respawn", 1]);
  const kept = JSON.parse(world.getDynamicProperty("jb:routine"));
  assert.deepEqual([kept.fails, kept.fail_why], [1, "the sidecar didn't answer"]);
  // Fresh starts the run's state over.
  send({ op: "respawn", id: "rs2" });
  send({ op: "plan", id: "p5", fresh: true });
  assert.equal(final("p5").tally.deaths, 0);
  // All but its home: a bed lost since the last run isn't swapped for an older one far off.
  const home = JSON.parse(world.getDynamicProperty("jb:routine"));
  world.setDynamicProperty("jb:routine", JSON.stringify({ ...home, home: [500, 64, 500] }));
  world.setDynamicProperty("jb:bot:placed", JSON.stringify([[0, 63, 0, "minecraft:overworld", "bed"]]));
  sim.overworld.setBlockAt({ x: 0, y: 63, z: 0 }, "minecraft:bed");
  send({ op: "plan", id: "p5h", fresh: true });
  assert.match(final("p5h").step.why, /its bed at \[500, 64, 500\] is gone/);
  world.setDynamicProperty("jb:routine", JSON.stringify({ ...home, home: null }));
  world.setDynamicProperty("jb:bot:placed", undefined);
  sim.overworld.setBlockAt({ x: 0, y: 63, z: 0 }, "minecraft:air");
  send({ op: "plan", id: "p5b", fresh: true });
  send({ op: "shear", id: "s5" });
  // A plan whose answer was lost: asked again, the same step, nothing learned.
  sim.die(bot);
  send({ op: "plan", id: "p8" });
  send({ op: "plan", id: "p9" });
  assert.deepEqual([final("p9").step.verb, final("p9").tally.deaths], ["respawn", 0]);
  assert.equal(JSON.parse(world.getDynamicProperty("jb:routine")).fails, 0);
  send({ op: "respawn", id: "rs3" });
  // Another verb between (the owner's): the step's own answer is still the one learned.
  send({ op: "say", id: "hi", text: "hello" });
  send({ op: "plan", id: "p10" });
  assert.equal(final("p10").tally.deaths, 1);
  // The body gone in this same load (a despawn): the run stops, never brings it back.
  send({ op: "despawn", id: "d" });
  send({ op: "plan", id: "p6" });
  assert.equal(final("p6").why, "no bot");
  // Gone with a reload (another load planned last): spawned back where it stood, once.
  const kept2 = JSON.parse(world.getDynamicProperty("jb:routine"));
  world.setDynamicProperty("jb:routine", JSON.stringify({ ...kept2, load: "an-older-load" }));
  send({ op: "plan", id: "p7" });
  assert.deepEqual(final("p7").step, { verb: "spawn", args: { at: { x: 0.5, y: 64, z: 0.5 } }, why: "the pack reloaded" });
  send({ op: "plan", id: "p11" });
  assert.equal(final("p11").why, "no bot");
});

// §B2b: back to where it died for its own things.
const holds = (bot, id) => {
  for (let i = 0; i < bot.inventory.size; i++) if (bot.inventory.getItem(i)?.typeId === id) return true;
  return false;
};

test("recover walks back to where it died and picks up only its own things", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_pickaxe", 1));
  bot.inventory.setItem(1, new ItemStack("minecraft:cobblestone", 20));
  loops(1);
  send({ op: "recover", id: "r0" });
  assert.equal(final("r0").why, "nothing of its own to pick up");
  bot.location = { x: 12, y: 64, z: 3 };
  sim.die(bot);
  bot.inventory.setItem(0, undefined);
  bot.inventory.setItem(1, undefined);
  const d = sim.overworld;
  d.dropItem(new ItemStack("minecraft:stone_pickaxe", 1), { x: 12.5, y: 64, z: 4 });
  d.dropItem(new ItemStack("minecraft:cobblestone", 20), { x: 11, y: 64, z: 2 });
  // Not a kind it had, and too far off to be its: another's, left lying.
  d.dropItem(new ItemStack("minecraft:diamond", 3), { x: 15.5, y: 64, z: 3 });
  d.dropItem(new ItemStack("minecraft:cobblestone", 5), { x: 30, y: 64, z: 3 });
  send({ op: "respawn", id: "rs" });
  assert.equal(final("rs").drops, 2);
  sim.flush();
  bot.auto = true;
  send({ op: "recover", id: "r" });
  for (let i = 0; i < 40 && !final("r"); i++) loops(1);
  const { at: _at, ...got } = strip(final("r"));
  assert.deepEqual(got, { ev: "bot", id: "r", status: "done", outcome: "picked up", recovered: 2, lying: 0 });
  assert.ok(holds(bot, "minecraft:stone_pickaxe") && holds(bot, "minecraft:cobblestone"));
  const left = d.entities.filter((e) => e.id === "minecraft:item").map((e) => e.item.typeId).sort();
  assert.deepEqual(left, ["minecraft:cobblestone", "minecraft:diamond"]);
  send({ op: "recover", id: "r2" });
  assert.equal(final("r2").why, "nothing of its own to pick up");
});

test("killed on a walk, recover walks to its things, never down an older mine's way", () => {
  const bot = mine({ length: 6 });
  for (let i = 0; i < 80 && bot.location.y > 62.5; i++) loops(1);
  send({ op: "stop", id: "st" });
  assert.equal(final("m").way_out, true);
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_pickaxe", 1));
  bot.location = { x: 20, y: 64, z: 0 };
  loops(1);
  send({ op: "go_to", id: "g", to: { x: 40, z: 0 } });
  sim.die(bot);
  bot.inventory.setItem(0, undefined);
  sim.overworld.dropItem(new ItemStack("minecraft:stone_pickaxe", 1), { x: 20.5, y: 64, z: 0.5 });
  send({ op: "respawn", id: "rs" });
  sim.flush();
  bot.auto = true;
  send({ op: "recover", id: "r" });
  for (let i = 0; i < 40 && !final("r"); i++) loops(1);
  const got = final("r");
  assert.equal(got.status, "done", JSON.stringify(got));
  assert.equal(got.way_out, undefined);
  assert.equal(bot.location.y, 64);
});

test("killed down a mine, recover goes back in by the mine's own way and keeps it for leave_mine", () => {
  const bot = mine({ length: 6 });
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_pickaxe", 1));
  for (let i = 0; i < 80 && bot.location.y > 62.5; i++) loops(1);
  loops(2);
  const deep = { ...bot.location };
  sim.die(bot);
  assert.equal(final("m").why, "the bot died");
  bot.inventory.setItem(0, undefined);
  sim.overworld.dropItem(new ItemStack("minecraft:stone_pickaxe", 1), { ...deep });
  send({ op: "respawn", id: "rs" });
  // The pickaxe, and what the dig had picked up and dropped with it.
  const lying = final("rs").drops;
  assert.ok(lying >= 1);
  sim.flush();
  bot.auto = true;
  send({ op: "recover", id: "r" });
  for (let i = 0; i < 80 && !final("r"); i++) loops(1);
  const got = final("r");
  assert.deepEqual([got.status, got.recovered, got.way_out], ["done", lying, true], JSON.stringify(got));
  assert.ok(bot.location.y < 64, JSON.stringify(bot.location));
  assert.ok(holds(bot, "minecraft:stone_pickaxe"));
  send({ op: "leave_mine", id: "out" });
  for (let i = 0; i < 80 && !final("out"); i++) loops(1);
  assert.equal(final("out").outcome, "out", JSON.stringify(final("out")));
});

// §B2b: the home's wall, after trial 10.
test("home_wall rings the bed with cobblestone round its inside, then shuts and opens the gate", () => {
  const bot = spawn();
  sim.overworld.solidGround = true;
  bot.straight = true;
  sim.overworld.setBlockAt({ x: 0, y: 64, z: 0 }, "minecraft:bed");
  world.setDynamicProperty("jb:bot:placed", JSON.stringify([[0, 64, 0, "minecraft:overworld", "bed"]]));
  bot.inventory.setItem(5, new ItemStack("minecraft:cobblestone", 10));
  protectNone();
  send({ op: "home_wall", id: "w0" });
  assert.deepEqual([final("w0").status, final("w0").need, final("w0").have], ["failed", 46, 10]);
  bot.inventory.setItem(6, new ItemStack("minecraft:cobblestone", 64));
  send({ op: "home_wall", id: "w" });
  // One block the game won't take from where the bot first stops (trial 13: the chest's edge)
  // goes in on a second try, from its spot's center.
  const realUse = bot.useItemInSlotOnBlock.bind(bot);
  let refused = 0;
  bot.useItemInSlotOnBlock = (slot, loc, face) => {
    if (loc.x === 3 && loc.y === 63 && loc.z === 0 && refused === 0) {
      refused += 1;
      return false;
    }
    return realUse(slot, loc, face);
  };
  for (let i = 0; i < 200 && !final("w"); i++) loops(1);
  assert.deepEqual([final("w").status, final("w").walled, final("w").blocks], ["done", true, 46], JSON.stringify(final("w")));
  assert.equal(refused, 1);
  bot.useItemInSlotOnBlock = realUse;
  const id = (x, y, z) => sim.overworld.getBlock({ x, y, z }).typeId;
  for (const [x, z] of [[-3, -3], [3, 0], [1, 3], [-1, 3], [0, -3]]) {
    assert.deepEqual([id(x, 64, z), id(x, 65, z)], ["minecraft:cobblestone", "minecraft:cobblestone"], `${x}, ${z}`);
  }
  assert.deepEqual([id(0, 64, 3), id(0, 65, 3)], ["minecraft:air", "minecraft:air"]);
  // It built from inside: never stood on the ring.
  assert.ok(bot.moves.every((m) => Math.max(Math.abs(m.x - 0.5), Math.abs(m.z - 0.5)) < 3));
  protectNone();
  send({ op: "home_wall", id: "again" });
  assert.deepEqual([final("again").status, final("again").walled], ["failed", true]);
  protectNone();
  send({ op: "home_wall", id: "c", gate: "close" });
  for (let i = 0; i < 40 && !final("c"); i++) loops(1);
  assert.equal(final("c").status, "done", JSON.stringify(final("c")));
  send({ op: "observe", id: "obs" });
  assert.equal(final("obs").obs.home.wall, "shut");
  // A bed moved while shut in: the old gate is still the one to open, from inside the old ring.
  sim.overworld.setBlockAt({ x: 5, y: 64, z: 0 }, "minecraft:bed");
  world.setDynamicProperty("jb:bot:placed", JSON.stringify([[5, 64, 0, "minecraft:overworld", "bed"]]));
  send({ op: "observe", id: "obs2" });
  assert.equal(final("obs2").obs.home.wall, "shut");
  protectNone();
  send({ op: "home_wall", id: "o0", gate: "open" });
  for (let i = 0; i < 40 && !final("o0"); i++) loops(1);
  assert.equal(final("o0").status, "done", JSON.stringify(final("o0")));
  assert.ok(bot.location.z < 3, "opened from inside");
  sim.overworld.setBlockAt({ x: 5, y: 64, z: 0 }, "minecraft:air");
  world.setDynamicProperty("jb:bot:placed", JSON.stringify([[0, 64, 0, "minecraft:overworld", "bed"]]));
  protectNone();
  send({ op: "home_wall", id: "c1", gate: "close" });
  for (let i = 0; i < 40 && !final("c1"); i++) loops(1);
  assert.equal(final("c1").status, "done", JSON.stringify(final("c1")));
  protectNone();
  send({ op: "home_wall", id: "o1", gate: "open" });
  for (let i = 0; i < 40 && !final("o1"); i++) loops(1);
  // Out to a spot past the north wall and back: by the south gate both ways.
  bot.moves = [];
  send({ op: "go_to", id: "out", to: { x: 0.5, z: -9.5 } });
  for (let i = 0; i < 200 && !final("out"); i++) loops(1);
  assert.equal(final("out").status, "done", JSON.stringify(final("out")));
  // Out the gate and round the ring's outside, never across it.
  const across = (ms) => ms.slice(1).some((m, i) => Math.max(Math.abs(m.x - 0.5), Math.abs(m.z - 0.5)) > 3.5 && Math.max(Math.abs(ms[i].x - 0.5), Math.abs(ms[i].z - 0.5)) > 3.5 && Math.sign(m.z - 0.5) !== Math.sign(ms[i].z - 0.5) && Math.abs(m.x - 0.5) < 3.5);
  assert.ok(bot.moves.some((m) => Math.abs(m.x - 0.5) < 0.6 && m.z > 4), JSON.stringify(bot.moves));
  assert.ok(bot.moves.some((m) => m.x > 4 && m.z < -3), JSON.stringify(bot.moves));
  assert.equal(across(bot.moves), false, JSON.stringify(bot.moves));
  bot.moves = [];
  send({ op: "go_to", id: "in", to: { x: 0.5, z: 0.5 } });
  for (let i = 0; i < 200 && !final("in"); i++) loops(1);
  assert.equal(final("in").status, "done", JSON.stringify(final("in")));
  assert.ok(bot.moves.some((m) => Math.abs(m.x - 0.5) < 0.6 && m.z > 4), JSON.stringify(bot.moves));
  assert.equal(across(bot.moves), false, JSON.stringify(bot.moves));
  assert.ok(Math.max(Math.abs(bot.location.x - 0.5), Math.abs(bot.location.z - 0.5)) < 3, "back inside");
  // A log past the north wall: collected by the south gate, not walked into the wall.
  sim.overworld.setBlockAt({ x: 0, y: 64, z: -8 }, "minecraft:oak_log");
  bot.moves = [];
  protectNone();
  send({ op: "collect", id: "log", block: "oak_log", count: 1 });
  for (let i = 0; i < 300 && !final("log"); i++) loops(1);
  assert.equal(final("log").broken, 1, JSON.stringify(final("log")));
  assert.ok(bot.moves.some((m) => Math.abs(m.x - 0.5) < 0.6 && m.z > 4), JSON.stringify(bot.moves));
  assert.equal(across(bot.moves), false, JSON.stringify(bot.moves));
  send({ op: "go_to", id: "in2", to: { x: 0.5, z: 0.5 } });
  for (let i = 0; i < 200 && !final("in2"); i++) loops(1);
  assert.equal(final("in2").status, "done", JSON.stringify(final("in2")));
  // A close cut after its first block: that stub is its own, and the gate reads shut.
  bot.placesNothingAt = new Set(["0,65,3"]);
  protectNone();
  send({ op: "home_wall", id: "c3", gate: "close" });
  for (let i = 0; i < 40 && !final("c3"); i++) loops(1);
  assert.equal(final("c3").status, "failed");
  bot.placesNothingAt = undefined;
  send({ op: "observe", id: "obs3" });
  assert.equal(final("obs3").obs.home.wall, "shut");
  protectNone();
  send({ op: "home_wall", id: "o3", gate: "open" });
  for (let i = 0; i < 40 && !final("o3"); i++) loops(1);
  assert.equal(final("o3").status, "done", JSON.stringify(final("o3")));
  assert.equal(id(0, 64, 3), "minecraft:air");
  protectNone();
  send({ op: "home_wall", id: "c4", gate: "close" });
  for (let i = 0; i < 40 && !final("c4"); i++) loops(1);
  assert.deepEqual([id(0, 64, 3), id(0, 65, 3)], ["minecraft:cobblestone", "minecraft:cobblestone"]);
  // Shut out behind the home: the walk home goes round to the gate and stops there, and
  // the gate opens from outside.
  const inside = { ...bot.location };
  bot.location = { x: 0.5, y: 64, z: -9.5 };
  bot.moves = [];
  send({ op: "go_to", id: "home", to: { x: 0.5, y: 64, z: 0.5 } });
  for (let i = 0; i < 200 && !final("home"); i++) loops(1);
  assert.deepEqual([final("home").status, final("home").outcome], ["done", "at its gate, shut"], JSON.stringify(final("home")));
  assert.ok(bot.location.z > 3, JSON.stringify(bot.location));
  assert.ok(bot.moves.some((m) => m.x > 4 && m.z < -3) && bot.moves.some((m) => m.x > 4 && m.z > 4), JSON.stringify(bot.moves));
  protectNone();
  send({ op: "home_wall", id: "oo", gate: "open" });
  for (let i = 0; i < 40 && !final("oo"); i++) loops(1);
  assert.equal(final("oo").status, "done", JSON.stringify(final("oo")));
  bot.location = inside;
  protectNone();
  send({ op: "home_wall", id: "c5", gate: "close" });
  for (let i = 0; i < 40 && !final("c5"); i++) loops(1);
  assert.equal(final("c5").status, "done", JSON.stringify(final("c5")));
  protectNone();
  send({ op: "home_wall", id: "o", gate: "open" });
  for (let i = 0; i < 40 && !final("o"); i++) loops(1);
  assert.equal(final("o").status, "done", JSON.stringify(final("o")));
  assert.deepEqual([id(0, 64, 3), id(0, 65, 3)], ["minecraft:air", "minecraft:air"]);
  send({ op: "observe", id: "ob" });
  assert.equal(final("ob").obs.home.wall, "open");
  // Only its own blocks are ever dug from the gate: a player's filling it stays put.
  sim.overworld.setBlockAt({ x: 0, y: 64, z: 3 }, "minecraft:cobblestone");
  protectNone();
  send({ op: "home_wall", id: "c2", gate: "close" });
  assert.match(final("c2").why, /something it didn't put there/);
  protectNone();
  send({ op: "home_wall", id: "o2", gate: "open" });
  assert.match(final("o2").why, /something it didn't put there/);
  assert.equal(id(0, 64, 3), "minecraft:cobblestone");
  // And nothing else goes in its gateway: a table placed from inside it goes aside.
  sim.overworld.setBlockAt({ x: 0, y: 64, z: 3 }, "minecraft:air");
  bot.location = { x: 0.5, y: 64, z: 1.5 };
  bot.view = { x: 0, y: 0, z: 1 };
  bot.inventory.setItem(7, new ItemStack("minecraft:crafting_table", 1));
  protectNone();
  send({ op: "place", id: "p", block: "crafting_table", at: "ahead" });
  for (let i = 0; i < 5 && !final("p"); i++) loops(1);
  assert.notDeepEqual(final("p").at, { x: 0, y: 64, z: 2 }, JSON.stringify(final("p")));
});

// §B2b: a night out of bed in a covered hole.
const holeUp = () => {
  const bot = spawn();
  sim.overworld.solidGround = true;
  bot.straight = true;
  bot.inventory.setItem(5, new ItemStack("minecraft:cobblestone", 4));
  protectNone();
  sim.timeOfDay = 14000;
  send({ op: "hole_up", id: "h" });
  return bot;
};
const feetAt = (bot) => [Math.floor(bot.location.x), Math.floor(bot.location.y), Math.floor(bot.location.z)];

test("hole_up digs down three, covers itself, waits for the sun, and climbs out a side stair", () => {
  const bot = holeUp();
  for (let i = 0; i < 80 && sim.overworld.getBlock({ x: 0, y: 63, z: 0 }).typeId !== "minecraft:cobblestone"; i++) loops(1);
  assert.deepEqual(feetAt(bot), [0, 61, 0], JSON.stringify(of("h").map(strip)));
  assert.equal(sim.overworld.getBlock({ x: 0, y: 63, z: 0 }).typeId, "minecraft:cobblestone");
  // A creeper over the cover sets off no flee, and the night goes on.
  sim.overworld.spawnEntity("minecraft:creeper", { x: 1.5, y: 64, z: 0.5 });
  loops(20);
  assert.ok(!of(null).some((l) => l.reflex === "flee"));
  assert.equal(final("h"), undefined);
  sim.overworld.entities.length = 0;
  // Cut short (a stop), and sent again: it carries on in the same hole.
  send({ op: "stop", id: "st" });
  assert.equal(final("h").hole, true);
  sim.logs.length = 0;
  send({ op: "hole_up", id: "h2" });
  loops(5);
  assert.equal(final("h2"), undefined);
  assert.deepEqual(feetAt(bot), [0, 61, 0]);
  sim.timeOfDay = R.HOLE_OUT_TICKS + 500;
  for (let i = 0; i < 120 && !final("h2"); i++) loops(1);
  assert.deepEqual([final("h2").status, final("h2").outcome, final("h2").hole], ["done", "out", false], JSON.stringify(final("h2")));
  assert.deepEqual(feetAt(bot), [0, 64, -3]);
  send({ op: "hole_up", id: "h3" });
  assert.notEqual(final("h3").status, "running");
});

test("hole_up begun by day rests in it until healed, and one begun at dusk waits for the sun", () => {
  const ready = (time, health) => {
    const bot = spawn();
    sim.overworld.solidGround = true;
    bot.straight = true;
    bot.inventory.setItem(5, new ItemStack("minecraft:cobblestone", 4));
    protectNone();
    sim.timeOfDay = time;
    bot.health.currentValue = health;
    return bot;
  };
  const bot = ready(5000, 6);
  send({ op: "hole_up", id: "r" });
  for (let i = 0; i < 80 && sim.overworld.getBlock({ x: 0, y: 63, z: 0 }).typeId !== "minecraft:cobblestone"; i++) loops(1);
  assert.deepEqual(feetAt(bot), [0, 61, 0]);
  loops(20);
  assert.equal(final("r"), undefined, "the sun is up, but it isn't healed");
  bot.health.currentValue = 18;
  for (let i = 0; i < 120 && !final("r"); i++) loops(1);
  assert.deepEqual([final("r").status, final("r").outcome, final("r").hole], ["done", "rested", false]);
  // Dug at dusk, well or not, it waits for the sun.
  ready(14000, 20);
  send({ op: "hole_up", id: "d" });
  loops(60);
  assert.equal(final("d"), undefined);
  // Cut short after the dark and sent again by day, it still answers as a night's.
  send({ op: "stop", id: "st" });
  sim.timeOfDay = 5000;
  protectNone();
  send({ op: "hole_up", id: "d2" });
  for (let i = 0; i < 120 && !final("d2"); i++) loops(1);
  assert.deepEqual([final("d2").status, final("d2").outcome], ["done", "out"]);
});

test("hole_up digs in a desert's sand, never through ice", () => {
  const bot = spawn();
  sim.overworld.solidGround = true;
  bot.inventory.setItem(5, new ItemStack("minecraft:cobblestone", 4));
  protectNone();
  sim.timeOfDay = 14000;
  for (let y = 61; y <= 63; y++) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, "minecraft:sand");
  send({ op: "hole_up", id: "s" });
  assert.equal(last().status, "running", JSON.stringify(last()));
  send({ op: "stop", id: "st" });
  send({ op: "despawn", id: "d" });
  const again = spawn();
  sim.overworld.solidGround = true;
  again.inventory.setItem(5, new ItemStack("minecraft:cobblestone", 4));
  protectNone();
  sim.overworld.setBlockAt({ x: 0, y: 63, z: 0 }, "minecraft:ice");
  send({ op: "hole_up", id: "i" });
  assert.match(final("i").why, /ice is in the way/);
  for (let y = 61; y <= 63; y++) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, undefined);
});

test("hole_up with no pickaxe digs soft stone by hand, with a plain block of its own to cover it", () => {
  const stony = () => {
    const bot = spawn();
    sim.overworld.solidGround = true;
    bot.inventory.setItem(20, undefined);
    protectNone();
    sim.timeOfDay = 14000;
    for (let x = -4; x <= 4; x++) for (let z = -4; z <= 4; z++) for (let y = 58; y <= 63; y++) sim.overworld.setBlockAt({ x, y, z }, "minecraft:stone");
    return bot;
  };
  // By hand stone drops nothing: with no plain block in the pack, no cover.
  stony();
  send({ op: "hole_up", id: "bare" });
  assert.match(final("bare").why, /needs a plain block/);
  send({ op: "despawn", id: "d" });
  const bot = stony();
  bot.inventory.setItem(5, new ItemStack("minecraft:cobblestone", 4));
  send({ op: "hole_up", id: "h" });
  assert.equal(last().status, "running", JSON.stringify(last()));
  send({ op: "stop", id: "st" });
  for (let x = -4; x <= 4; x++) for (let z = -4; z <= 4; z++) for (let y = 58; y <= 63; y++) sim.overworld.setBlockAt({ x, y, z }, undefined);
});

test("hole_up cut short mid-dig carries on down the same shaft", () => {
  const bot = holeUp();
  for (let i = 0; i < 80 && Math.floor(bot.location.y) > 62; i++) loops(1);
  assert.equal(final("h"), undefined);
  send({ op: "stop", id: "st" });
  assert.equal(final("h").hole, true);
  send({ op: "hole_up", id: "h2" });
  for (let i = 0; i < 80 && sim.overworld.getBlock({ x: 0, y: 63, z: 0 }).typeId !== "minecraft:cobblestone"; i++) loops(1);
  assert.deepEqual(feetAt(bot), [0, 61, 0], JSON.stringify(of("h2").map(strip)));
});

test("hole_up that can't dig its first block leaves no hole behind", () => {
  const bot = holeUp();
  // The game won't break the top block: still on the ground when it gives up.
  bot.breakBlock = () => {};
  sim.advance(R.BREAK_MAX_TICKS + 4 * R.LOOP_TICKS);
  assert.deepEqual([final("h").status, final("h").why, final("h").hole], ["failed", "a block wouldn't break", false]);
});

test("hole_up refuses over a cave, without a block to cover it, or with no points sent", () => {
  let bot = spawn();
  sim.overworld.solidGround = true;
  send({ op: "hole_up", id: "a" });
  assert.equal(final("a").status, "refused");
  protectNone();
  sim.overworld.setBlockAt({ x: 0, y: 60, z: 0 }, "minecraft:air");
  send({ op: "hole_up", id: "b" });
  assert.match(final("b").why, /cave or a drop/);
  assert.equal(final("b").hole, false);
  sim.overworld.setBlockAt({ x: 1, y: 61, z: 0 }, "minecraft:air");
  sim.overworld.setBlockAt({ x: 0, y: 60, z: 0 }, "minecraft:stone");
  send({ op: "hole_up", id: "c" });
  assert.match(final("c").why, /cave is beside/);
  send({ op: "despawn", id: "d" });
  sim.overworld = new Dimension();
  bot = spawn();
  sim.overworld.solidGround = true;
  protectNone();
  // Ground of a kind that isn't a plain block, and none carried.
  for (const y of [61, 62, 63]) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, "minecraft:coal_ore");
  send({ op: "hole_up", id: "e" });
  assert.match(final("e").why, /plain block/);
});

test("a strip mine fills a one-block gap under a stair step once, with a plain block", () => {
  sim.overworld.solidGround = true;
  sim.overworld.setBlockAt({ x: 0, y: 62, z: -1 }, "minecraft:air");
  const bot = mine();
  bot.inventory.setItem(5, new ItemStack("minecraft:dirt", 3));
  for (let i = 0; i < 80 && !final("m"); i++) loops(1);
  assert.equal(final("m").outcome, "finished", JSON.stringify(final("m")));
  assert.equal(sim.overworld.getBlock({ x: 0, y: 62, z: -1 }).typeId, "minecraft:dirt");
  // Two open blocks under the step is a drop, never filled.
  send({ op: "despawn", id: "d" });
  sim.overworld = new Dimension();
  sim.logs.length = 0;
  sim.overworld.solidGround = true;
  for (const y of [62, 61]) sim.overworld.setBlockAt({ x: 0, y, z: -1 }, "minecraft:air");
  const again = mine();
  again.inventory.setItem(5, new ItemStack("minecraft:dirt", 3));
  for (let i = 0; i < 80 && !final("m"); i++) loops(1);
  assert.match(final("m").outcome, /cave or a drop/);
  assert.equal(sim.overworld.getBlock({ x: 0, y: 62, z: -1 }).typeId, "minecraft:air");
});

test("a strip mine digs falling gravel again, and out of time it still walks home", () => {
  sim.overworld.solidGround = true;
  const bot = mine({ down: 0, length: 2 });
  const gravel = { x: 1, y: 64, z: 0 };
  sim.overworld.setBlockAt(gravel, "minecraft:gravel");
  // Twice more gravel falls into the dug block, then it stays open.
  let refills = 2;
  const breakBlock = bot.breakBlock.bind(bot);
  bot.breakBlock = (loc) => {
    const was = sim.overworld.getBlock(loc).typeId;
    breakBlock(loc);
    if (was === "minecraft:gravel" && refills-- > 0) sim.overworld.setBlockAt(loc, "minecraft:gravel");
    return true;
  };
  for (let i = 0; i < 200 && !final("m"); i++) loops(1);
  assert.equal(final("m").outcome, "finished", JSON.stringify(final("m")));
  assert.equal(sim.overworld.getBlock(gravel).typeId, "minecraft:air");
  // Gravel that never stops: the mine runs out of time first, and comes home.
  send({ op: "despawn", id: "d" });
  sim.overworld = new Dimension();
  sim.logs.length = 0;
  sim.overworld.solidGround = true;
  const again = mine({ down: 0, length: 1 });
  sim.overworld.setBlockAt(gravel, "minecraft:gravel");
  const brk = again.breakBlock.bind(again);
  again.breakBlock = (loc) => {
    brk(loc);
    sim.overworld.setBlockAt(loc, "minecraft:gravel");
    return true;
  };
  for (let i = 0; i < 400 && !final("m"); i++) loops(1);
  assert.equal(final("m").status, "done", JSON.stringify(final("m")));
  assert.match(final("m").outcome, /out of time|kept falling/);
  assert.deepEqual([Math.floor(again.location.x), Math.floor(again.location.z)], [0, 0]);
});

test("a strip mine digs out gravel fallen into its way back, with what it holds", () => {
  // A walk into a solid block goes nowhere, as in the game.
  const solid = (p) => {
    const move = p.moveToLocation.bind(p);
    p.moveToLocation = (loc, o) => {
      const at = { x: Math.floor(loc.x), y: Math.floor(loc.y), z: Math.floor(loc.z) };
      const body = [at, { ...at, y: at.y + 1 }].map((l) => sim.overworld.getBlock(l).typeId);
      if (body.some((id) => id !== "minecraft:air")) return p.moves.push({ ...loc, ...o });
      return move(loc, o);
    };
    return p;
  };
  const bot = solid(mine({ down: 0, length: 2 }));
  const fallen = { x: 1, y: 64, z: 0 };
  for (let i = 0; i < 80 && Math.floor(bot.location.x) < 2; i++) loops(1);
  assert.equal(Math.floor(bot.location.x), 2);
  // Gravel falls into the tunnel behind it, once the digging is done.
  sim.overworld.setBlockAt(fallen, "minecraft:gravel");
  for (let i = 0; i < 200 && !final("m"); i++) loops(1);
  const got = final("m");
  assert.equal(got.status, "done", JSON.stringify(got));
  assert.equal(sim.overworld.getBlock(fallen).typeId, "minecraft:air");
  assert.deepEqual([Math.floor(bot.location.x), Math.floor(bot.location.z)], [0, 0]);
  // A block there that won't break: stuck on the way back, as before.
  send({ op: "despawn", id: "d" });
  sim.overworld = new Dimension();
  sim.logs.length = 0;
  const again = solid(mine({ down: 0, length: 2 }));
  for (let i = 0; i < 80 && Math.floor(again.location.x) < 2; i++) loops(1);
  sim.overworld.setBlockAt(fallen, "minecraft:gravel");
  again.breaks = false;
  for (let i = 0; i < 400 && !final("m"); i++) loops(1);
  assert.equal(final("m").status, "failed", JSON.stringify(final("m")));
  assert.match(final("m").outcome, /stuck on the way back/);
});

test("a mine's way back digs out a block over the head of a step up, for the jump", () => {
  // A step up is a jump: it needs the block two over where the body stands open.
  const jumpy = (p) => {
    const move = p.moveToLocation.bind(p);
    p.moveToLocation = (loc, o) => {
      const at = { x: Math.floor(loc.x), y: Math.floor(loc.y), z: Math.floor(loc.z) };
      const here = { x: Math.floor(p.location.x), y: Math.floor(p.location.y), z: Math.floor(p.location.z) };
      const body = [at, { ...at, y: at.y + 1 }, ...(at.y > here.y ? [{ ...here, y: here.y + 2 }] : [])];
      if (body.some((l) => sim.overworld.getBlock(l).typeId !== "minecraft:air")) return p.moves.push({ ...loc, ...o });
      return move(loc, o);
    };
    return p;
  };
  const bot = jumpy(mine({ down: 3, length: 2 }));
  const head = { x: 0, y: 63, z: -1 };
  for (let i = 0; i < 120 && Math.floor(bot.location.x) < 1; i++) loops(1);
  assert.equal(Math.floor(bot.location.x), 1);
  sim.overworld.setBlockAt(head, "minecraft:dirt");
  for (let i = 0; i < 300 && !final("m"); i++) loops(1);
  assert.equal(final("m").status, "done", JSON.stringify(final("m")));
  assert.equal(sim.overworld.getBlock(head).typeId, "minecraft:air");
  // Under gravel it is left: dug, the gravel would fall onto the bot.
  send({ op: "despawn", id: "d" });
  sim.overworld = new Dimension();
  sim.logs.length = 0;
  const under = jumpy(mine({ down: 3, length: 2 }));
  for (let i = 0; i < 120 && Math.floor(under.location.x) < 1; i++) loops(1);
  sim.overworld.setBlockAt(head, "minecraft:dirt");
  sim.overworld.setBlockAt({ ...head, y: head.y + 1 }, "minecraft:gravel");
  for (let i = 0; i < 300 && !final("m"); i++) loops(1);
  assert.match(final("m").outcome, /stuck on the way back/);
  assert.equal(sim.overworld.getBlock(head).typeId, "minecraft:dirt");
});

test("a mine digs again a spot gravel fell back into, and backs off a step up it stuck on", () => {
  const bot = mine({ down: 3, length: 2 });
  const move = bot.moveToLocation.bind(bot);
  const spot = { x: 0, y: 61, z: -1 };
  let filled = false;
  // Gravel falls into the third step as the bot steps in, once.
  bot.moveToLocation = (loc, o) => {
    const at = { x: Math.floor(loc.x), y: Math.floor(loc.y), z: Math.floor(loc.z) };
    if (!filled && at.x === spot.x && at.y === spot.y && at.z === spot.z) {
      filled = true;
      sim.overworld.setBlockAt(spot, "minecraft:gravel");
    }
    if (sim.overworld.getBlock(at).typeId !== "minecraft:air") return bot.moves.push({ ...loc, ...o });
    return move(loc, o);
  };
  for (let i = 0; i < 120 && Math.floor(bot.location.x) < 1; i++) loops(1);
  assert.ok(filled);
  assert.equal(Math.floor(bot.location.x), 1, JSON.stringify(final("m")));
  // On the way back the step up off the bottom won't take until the bot has stood
  // somewhere else since: as on the box, a fresh run at it climbs it.
  const up = { x: -1, y: 62, z: -1 };
  let refused = false;
  let since = false;
  const walk = bot.moveToLocation;
  bot.moveToLocation = (loc, o) => {
    const at = { x: Math.floor(loc.x), y: Math.floor(loc.y), z: Math.floor(loc.z) };
    const target = at.x === up.x && at.y === up.y && at.z === up.z;
    if (target && !since) {
      refused = true;
      return bot.moves.push({ ...loc, ...o });
    }
    if (!target && refused) since = true;
    return walk(loc, o);
  };
  for (let i = 0; i < 400 && !final("m"); i++) loops(1);
  assert.ok(refused);
  assert.equal(final("m").status, "done", JSON.stringify(final("m")));
});

test("a strip mine stuck mid-stair walks home from the step it last stood on", () => {
  sim.overworld.solidGround = true;
  const bot = mine({ down: 3, length: 2 });
  const plan = R.stripPlan({ x: 0, y: 64, z: 0 }, { dir: "east", down: 3, length: 2 });
  const third = plan[2].to;
  const move = bot.moveToLocation.bind(bot);
  // The third stair step: the bot drops in, then never gets its feet there.
  bot.moveToLocation = (to, o) => {
    if (Math.floor(to.x) === third.x && Math.floor(to.z) === third.z && to.y === third.y) {
      bot.location = { x: third.x + 0.9, y: third.y + 0.4, z: third.z + 0.5 };
      return;
    }
    move(to, o);
  };
  for (let i = 0; i < 200 && !final("m"); i++) loops(1);
  assert.equal(final("m").status, "done", JSON.stringify(final("m")));
  assert.match(final("m").outcome, /couldn't step/);
  assert.deepEqual([Math.floor(bot.location.x), bot.location.y, Math.floor(bot.location.z)], [0, 64, 0]);
});

// §B3: the camera's look, an op beside any verb.
const viewOf = (id) => {
  const parts = lines().filter((l) => l.ev === "view" && l.id === id).sort((a, b) => a.part - b.part);
  return parts.length && parts.length === parts[0].of ? JSON.parse(parts.map((p) => p.data).join("")) : null;
};
const decodeView = (v) => {
  const out = [];
  for (let i = 0; i < v.r.length; ) {
    const c = R.PAL.indexOf(v.r[i++]);
    let len = "";
    while (i < v.r.length && /[0-9a-z]/.test(v.r[i])) len += v.r[i++];
    for (let k = 0; k < (len ? parseInt(len, 36) : 1); k++) out.push(v.p[c]);
  }
  return out;
};

test("a look reads the box around the bot over a few ticks and sends it as view parts", () => {
  const bot = spawn();
  sim.overworld.solidGround = true;
  sim.overworld.setBlockAt({ x: 2, y: 64, z: -3 }, "minecraft:oak_log");
  sim.overworld.spawnEntity("minecraft:zombie", { x: 1, y: 64, z: -2 });
  const friend = sim.player("Quorra", "-9");
  friend.location = { x: -1, y: 64, z: -1 };
  bot.view = { x: 0, y: 0, z: -1 };
  // Beside a running verb, never "busy".
  send({ op: "go_to", id: "g", to: { x: 0, z: -40 } });
  send({ op: "look", id: "l", ahead: 40 });
  assert.equal(last().status, "running", JSON.stringify(last()));
  send({ op: "look", id: "l2" });
  assert.match(final("l2").why, /already being read/);
  loops(1);
  assert.equal(final("l"), undefined, "a big box takes more than one tick");
  for (let i = 0; i < 10 && !final("l"); i++) loops(1);
  assert.equal(final("l").status, "done");
  const v = viewOf("l");
  assert.equal(final("l").count, lines().filter((x) => x.ev === "view" && x.id === "l").length);
  const ids = decodeView(v);
  assert.equal(ids.length, v.s[0] * v.s[1] * v.s[2]);
  const at = (x, y, z) => ids[((y - v.o[1]) * v.s[2] + (z - v.o[2])) * v.s[0] + (x - v.o[0])];
  assert.equal(at(2, 64, -3), "oak_log");
  assert.equal(at(0, 63, 0), "grass_block");
  assert.equal(at(0, 65, 0), "air");
  assert.deepEqual(v.bot.d, [0, 0, -1]);
  assert.equal(typeof v.t, "number");
  // Kinds and places only: the player is "player", never Quorra.
  assert.ok(v.ents.some((e) => e.k === "zombie" && e.x === 1 && e.z === -2));
  assert.ok(v.ents.some((e) => e.k === "player" && e.x === -1 && e.z === -1));
  for (const e of v.ents) assert.deepEqual(Object.keys(e).sort(), ["k", "x", "y", "z"]);
  assert.ok(!JSON.stringify(v).includes("Quorra"));
  for (const l of sim.logs.filter((x) => x.includes('"ev":"view"'))) assert.ok(l.length < R.VIEW_PART_MAX + 200);
  assert.equal(final("g"), undefined, "the walk is still going");
});

// ---- B2b: the bot's own chests and bed ------------------------------------------------

const ownBlocks = (...entries) =>
  world.setDynamicProperty("jb:bot:placed", JSON.stringify(entries.map(([l, id]) => [l.x, l.y, l.z, "minecraft:overworld", id])));

test("deposit puts all but the kit in its own chest, and withdraw takes some back", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_pickaxe", 1));
  bot.inventory.setItem(1, new ItemStack("minecraft:cobblestone", 40));
  bot.inventory.setItem(2, new ItemStack("minecraft:bread", 3));
  bot.inventory.setItem(3, new ItemStack("minecraft:raw_iron", 5));
  const at = { x: 2, y: 64, z: 0 };
  const chest = sim.overworld.placeChest(at);
  // Not on the record: never its chest.
  send({ op: "deposit", id: "d0", items: "all_but_kit" });
  assert.match(last().why, /needs a chest it placed/);
  ownBlocks([at, "chest"]);
  send({ op: "deposit", id: "d", items: "all_but_kit" });
  assert.deepEqual(strip(last()), { ev: "bot", id: "d", status: "done", moved: { cobblestone: 40, raw_iron: 5 }, at });
  assert.deepEqual([last().obs.inv.stone_pickaxe, last().obs.inv.bread, last().obs.inv.cobblestone], [1, 3, undefined]);
  // What's worth more goes in first, rubble after.
  assert.deepEqual([chest.getItem(0).typeId, chest.getItem(1).typeId], ["minecraft:raw_iron", "minecraft:cobblestone"]);
  send({ op: "deposit", id: "d2", items: ["cobblestone"] });
  assert.equal(last().why, "nothing to put away");
  send({ op: "withdraw", id: "w", item: "raw_iron", count: 2 });
  assert.deepEqual(strip(last()), { ev: "bot", id: "w", status: "done", item: "raw_iron", count: 2, at });
  assert.equal(last().obs.inv.raw_iron, 2);
  send({ op: "withdraw", id: "w2", item: "diamond", count: 1 });
  assert.match(last().why, /no diamond in the chest/);
  // What comes back is the stack itself: its enchantments come with it.
  const pick = new ItemStack("minecraft:iron_pickaxe", 1);
  pick.enchants = ["efficiency"];
  chest.setItem(5, pick);
  send({ op: "withdraw", id: "w3", item: "iron_pickaxe", count: 1 });
  assert.equal(last().status, "done");
  const back = [...Array(bot.inventory.size).keys()].map((i) => bot.inventory.getItem(i)).find((it) => it?.typeId === "minecraft:iron_pickaxe");
  assert.deepEqual(back.enchants, ["efficiency"]);
  // A chest full of rubble: the smallest stack of it is thrown out for what's worth more,
  // and 128 cobblestone are always kept (trial 28, 2027-01-01).
  for (let i = 0; i < chest.size; i++) chest.setItem(i, new ItemStack(i < 3 ? "minecraft:cobblestone" : "minecraft:dirt", 64));
  chest.setItem(4, new ItemStack("minecraft:dirt", 10));
  send({ op: "deposit", id: "d3", items: ["raw_iron"] });
  assert.deepEqual([last().status, last().moved, last().thrown], ["done", { raw_iron: 2 }, { dirt: 10 }]);
  assert.equal(chest.getItem(4).typeId, "minecraft:raw_iron");
  // Rubble in the pack, with no room: thrown away, not carried.
  bot.inventory.addItem(new ItemStack("minecraft:granite", 20));
  send({ op: "deposit", id: "d4", items: ["granite"] });
  assert.deepEqual([last().status, last().moved, last().thrown], ["done", {}, { granite: 20 }]);
  assert.equal(last().obs.inv.granite, undefined);
  // Nothing but its keep of cobblestone and things worth more: the rest stays with the bot.
  for (let i = 0; i < chest.size; i++) chest.setItem(i, new ItemStack(i < 2 ? "minecraft:cobblestone" : "minecraft:diamond", 64));
  bot.inventory.addItem(new ItemStack("minecraft:raw_gold", 3));
  send({ op: "deposit", id: "d5", items: ["raw_gold"] });
  assert.deepEqual([last().status, last().why], ["failed", "the chest is full"]);
  assert.equal(last().obs.inv.raw_gold, 3);
});

test("sleep lies down in its own bed at night, and the night passes", () => {
  const bot = spawn();
  const at = { x: 1, y: 64, z: 0 };
  send({ op: "sleep", id: "s0" });
  assert.match(last().why, /needs a bed it placed/);
  sim.overworld.setBlockAt(at, "minecraft:bed");
  ownBlocks([at, "bed"]);
  // By day the game won't have it.
  send({ op: "sleep", id: "s1" });
  sim.advance(R.SLEEP_START_TICKS + 2 * R.LOOP_TICKS);
  assert.match(final("s1").why, /only at night/);
  sim.timeOfDay = 18000;
  const z = sim.overworld.spawnMob("minecraft:zombie", { x: 5, y: 64, z: 0 });
  send({ op: "sleep", id: "s2" });
  assert.match(last().why, /hostile mob is within 8/);
  z.loc.x = 40;
  send({ op: "sleep", id: "s3" });
  sim.advance(sim.sleepTicks + 3 * R.LOOP_TICKS);
  assert.deepEqual(strip(final("s3")), { ev: "bot", id: "s3", status: "done", outcome: "slept", skipped: true, at });
  assert.deepEqual(bot.uses.at(-1), { interact: at, face: "Up" });
  // With players still up, it waits in bed and says so.
  sim.timeOfDay = 18000;
  sim.nightSkips = false;
  send({ op: "sleep", id: "s4" });
  sim.advance(R.SLEEP_WAIT_TICKS + 2 * R.LOOP_TICKS);
  assert.deepEqual([final("s4").status, final("s4").why, final("s4").skipped], ["failed", "the night goes on: players still up", false]);
  // Never left in bed: the next walk starts on its feet.
  assert.equal(bot.isSleeping, false);
  // Woken before the night passed (a hit, the bed broken): not "slept".
  send({ op: "sleep", id: "s5" });
  sim.advance(2 * R.LOOP_TICKS);
  assert.equal(bot.isSleeping, true);
  bot.inBedSince = undefined;
  sim.advance(2 * R.LOOP_TICKS);
  assert.deepEqual([final("s5").status, final("s5").why], ["failed", "woken before the night passed"]);
  // A stop gets it out of bed too.
  send({ op: "sleep", id: "s6" });
  sim.advance(2 * R.LOOP_TICKS);
  send({ op: "stop", id: "st" });
  assert.equal(bot.isSleeping, false);
  sim.nightSkips = true;
  sim.timeOfDay = 1000;
});

test("the bot opens only a single chest of its own, and never places one to join another", () => {
  const bot = spawn();
  protectNone();
  bot.inventory.setItem(0, new ItemStack("minecraft:cobblestone", 4));
  bot.inventory.setItem(1, new ItemStack("minecraft:chest", 1));
  const at = { x: 2, y: 64, z: 0 };
  sim.overworld.placeChest(at, 54);
  ownBlocks([at, "chest"]);
  send({ op: "deposit", id: "d", items: ["cobblestone"] });
  assert.match(last().why, /joined to another chest/);
  // Ahead (north) and left are beside a player's chest: it goes elsewhere.
  for (const [x, z] of [[0, -1], [1, 0], [-1, 0], [0, 1]]) sim.overworld.setBlockAt({ x, y: 63, z }, "minecraft:grass_block");
  sim.overworld.setBlockAt({ x: -1, y: 64, z: -1 }, "minecraft:chest");
  send({ op: "place", id: "p", block: "chest" });
  loops(3);
  const at2 = final("p").at;
  assert.equal(final("p").status, "done");
  for (const [dx, dz] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
    assert.notEqual(sim.overworld.getBlock({ x: at2.x + dx, y: 64, z: at2.z + dz })?.typeId, "minecraft:chest");
  }
});

test("a bed's head half gets the same checks as its foot", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:bed", 1));
  for (const [x, z] of [[0, -1], [1, 0], [-1, 0], [0, 1]]) sim.overworld.setBlockAt({ x, y: 63, z }, "minecraft:grass_block");
  // Facing north: ahead's head would be on (0, 64, -2), which is full.
  sim.overworld.setBlockAt({ x: 0, y: 64, z: -2 }, "minecraft:stone");
  protectNone();
  send({ op: "place", id: "b", block: "bed" });
  loops(3);
  assert.notDeepEqual(final("b").at, { x: 0, y: 64, z: -1 });
});

test("a bed it places is where it respawns, beside the bed where it stood", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:bed", 1));
  for (const z of [-1, -2]) sim.overworld.setBlockAt({ x: 0, y: 63, z }, "minecraft:grass_block");
  world.setDynamicProperty("jb:routine", JSON.stringify({ home: [500, 64, 500], mines: 3 }));
  protectNone();
  send({ op: "place", id: "bh", block: "bed" });
  loops(3);
  assert.equal(final("bh").status, "done", JSON.stringify(of("bh")));
  // The routine's last home is forgotten: this bed is the next run's.
  assert.equal(JSON.parse(world.getDynamicProperty("jb:routine")).home, null);
  assert.equal(final("bh").spawn, true);
  assert.deepEqual([bot.spawnPoint.x, bot.spawnPoint.y, bot.spawnPoint.z], [0, 64, 0]);
  assert.equal(bot.spawnPoint.dimension, bot.dimension);
});

test("a straw bed it places is slept in, and moves neither its home nor its respawn", () => {
  const bot = spawn();
  bot.inventory.setItem(0, new ItemStack("minecraft:straw_bed", 1));
  for (const z of [-1, -2]) sim.overworld.setBlockAt({ x: 0, y: 63, z }, "minecraft:grass_block");
  world.setDynamicProperty("jb:routine", JSON.stringify({ home: [500, 64, 500], mines: 3 }));
  protectNone();
  const before = bot.spawnPoint;
  send({ op: "place", id: "sb", block: "straw_bed" });
  loops(3);
  assert.equal(final("sb").status, "done", JSON.stringify(of("sb")));
  assert.equal("spawn" in final("sb"), false);
  assert.deepEqual(JSON.parse(world.getDynamicProperty("jb:routine")).home, [500, 64, 500]);
  assert.deepEqual(bot.spawnPoint, before);
  sim.timeOfDay = 18000;
  send({ op: "sleep", id: "ss" });
  sim.advance(sim.sleepTicks + 3 * R.LOOP_TICKS);
  assert.deepEqual([final("ss").outcome, final("ss").at], ["slept", final("sb").at]);
  sim.timeOfDay = 1000;
});

test("shear walks to the nearest sheep it may shear, shears it and picks up its wool", () => {
  const bot = spawn();
  bot.auto = true;
  bot.inventory.setItem(3, new ItemStack("minecraft:shears", 1));
  send({ op: "shear", id: "np" });
  assert.match(last().why, /protected points aren't loaded/);
  protectNone();
  const named = sim.overworld.spawnMob("minecraft:sheep", { x: 2, y: 64, z: 0 }, { nameTag: "Fluffy" });
  const lamb = sim.overworld.spawnMob("minecraft:sheep", { x: 3, y: 64, z: 0 }, { baby: true });
  send({ op: "shear", id: "none" });
  // A lamb and a named one: nothing to wait by, so the routine walks on.
  assert.match(last().why, /^no sheep the bot may shear within 40 blocks: none near will grow wool soon$/);
  const sheep = sim.overworld.spawnMob("minecraft:sheep", { x: 8, y: 64, z: 0 }, { color: "red" });
  // Wool already lying by it is someone else's: never walked to, never counted.
  sim.overworld.dropItem(new ItemStack("minecraft:blue_wool", 5), { x: 9.5, y: 64, z: 1 });
  sim.shearGives = 2;
  send({ op: "shear", id: "sh" });
  for (let i = 0; i < 40 && !final("sh"); i++) loops(1);
  assert.deepEqual([final("sh").status, final("sh").outcome, final("sh").count], ["done", "sheared", 2]);
  assert.equal(sheep.sheared, true);
  assert.equal(sheep.health, 20, "never hit");
  assert.ok(!named.sheared && !lamb.sheared);
  // A shorn one by it grows wool back: the plain answer, which the routine waits on.
  send({ op: "shear", id: "shorn" });
  assert.match(last().why, /^no sheep the bot may shear within 40 blocks$/);
  assert.equal(final("sh").obs.inv.red_wool, 2);
  assert.equal(final("sh").obs.inv.blue_wool, undefined);
  // Sheared already: none left to shear.
  send({ op: "shear", id: "again" });
  assert.match(last().why, /no sheep the bot may shear/);
});

test("a leg out to sheep stops once one is in sight, and sheep are seen past the mob range", () => {
  const bot = spawn();
  bot.auto = true;
  protectNone();
  world.setDynamicProperty("jb:routine", JSON.stringify({ pending: { step: { verb: "go_to", args: { x: 96, z: 0 }, roam: true } } }));
  send({ op: "go_to", id: "g", to: { x: 96, z: 0 } });
  loops(3);
  assert.equal(final("g"), undefined);
  // Outside the window the points were sent for: not one the shear may take.
  assert.ok(bot.location.x + 30 > R.WINDOW);
  const sx = bot.location.x + 30;
  sim.overworld.spawnMob("minecraft:sheep", { x: sx, y: 64, z: 0 });
  loops(3);
  assert.equal(final("g"), undefined);
  send({ op: "protect", id: "pp", mode: "replace", center: [sx, 0, 0], points: [], done: true });
  for (let i = 0; i < 10 && !final("g"); i++) loops(1);
  assert.deepEqual([final("g").status, final("g").outcome], ["done", "sheep in sight"]);
  // Seen past the mob range, in what it observes.
  sim.overworld.spawnMob("minecraft:sheep", { x: bot.location.x - 30, y: 64, z: 0 });
  send({ op: "observe", id: "o" });
  assert.ok(final("o").obs.mobs.some((m) => m.type === "sheep" && m.d > R.MOB_RANGE), JSON.stringify(final("o").obs.mobs));
  // Any other walk goes on past it.
  send({ op: "go_to", id: "h", to: { x: 200, z: 0 } });
  loops(6);
  assert.equal(final("h"), undefined);
});

test("shear with no shears kills the sheep and picks up the wool it drops", () => {
  const bot = spawn();
  bot.auto = true;
  bot.inventory.setItem(2, new ItemStack("minecraft:stone_sword", 1));
  protectNone();
  const lamb = sim.overworld.spawnMob("minecraft:sheep", { x: 2, y: 64, z: 0 }, { baby: true });
  const sheep = sim.overworld.spawnMob("minecraft:sheep", { x: 6, y: 64, z: 0 }, { color: "white" });
  sim.overworld.dropItem(new ItemStack("minecraft:blue_wool", 5), { x: 8.5, y: 64, z: 1 });
  // As the game: a sheep with its wool drops one on death.
  const hit = bot.attackEntity.bind(bot);
  // As the game: its wool only once the death has played out, a second on.
  bot.attackEntity = (e) => {
    const r = hit(e);
    if (e.record.dead) {
      const at = { ...e.record.loc };
      system.runTimeout(() => sim.overworld.dropItem(new ItemStack("minecraft:white_wool", 1), at), R.DEATH_DROP_TICKS - 5);
    }
    return r;
  };
  send({ op: "shear", id: "k" });
  for (let i = 0; i < 80 && !final("k"); i++) loops(1);
  assert.deepEqual([final("k").status, final("k").outcome, final("k").count], ["done", "killed", 1], JSON.stringify(final("k")));
  assert.ok(sheep.dead && !lamb.dead);
  assert.equal(final("k").obs.inv.white_wool, 1);
  assert.equal(final("k").obs.inv.blue_wool, undefined);
});

test("a sheep the shear couldn't reach in time is passed over for a while", () => {
  const bot = spawn();
  bot.inventory.setItem(3, new ItemStack("minecraft:shears", 1));
  protectNone();
  sim.overworld.spawnMob("minecraft:sheep", { x: 10, y: 64, z: 0 });
  // The body never gets there: a chase that runs out of time.
  send({ op: "shear", id: "a" });
  for (let i = 0; i < 200 && !final("a"); i++) loops(1);
  assert.deepEqual([final("a").status, final("a").outcome], ["failed", "timeout"]);
  send({ op: "shear", id: "b" });
  assert.match(last().why, /^no sheep the bot may shear within 40 blocks: the ones near can't be reached$/);
  // Out of what it observes too, so the routine walks on instead of waiting by it.
  send({ op: "observe", id: "o" });
  assert.ok(!final("o").obs.mobs.some((m) => m.type === "sheep"));
  sim.advance(R.SHUN_TICKS);
  protectNone();
  send({ op: "shear", id: "c" });
  assert.equal(last().status, "running");
});

test("shear leaves a sheep by a protected point, and fails when the game won't shear", () => {
  const bot = spawn();
  bot.auto = true;
  bot.inventory.setItem(0, new ItemStack("minecraft:shears", 1));
  send({ op: "protect", id: "pp", mode: "replace", center: [0, 0, 0], points: [[3, 64, 0, 0]], done: true });
  const penned = sim.overworld.spawnMob("minecraft:sheep", { x: 2, y: 64, z: 0 });
  send({ op: "shear", id: "pen" });
  assert.match(last().why, /no sheep the bot may shear/);
  assert.equal(penned.sheared, undefined);
  protectNone();
  sim.shearRefused = true;
  send({ op: "shear", id: "sh" });
  for (let i = 0; i < 12 && !final("sh"); i++) loops(1);
  sim.shearRefused = false;
  assert.deepEqual([final("sh").status, final("sh").outcome], ["failed", "the game didn't shear it"]);
  // Wandered into a pen mid-walk: left alone.
  sim.overworld.entities = sim.overworld.entities.filter((e) => e !== penned);
  bot.auto = false;
  const wanderer = sim.overworld.spawnMob("minecraft:sheep", { x: 6, y: 64, z: 0 });
  send({ op: "shear", id: "wander" });
  send({ op: "protect", id: "pp2", mode: "replace", center: [0, 0, 0], points: [[20, 64, 0, 0]], done: true });
  wanderer.loc = { x: 18, y: 64, z: 0 };
  loops(2);
  assert.deepEqual([final("wander").status, final("wander").outcome], ["failed", "the sheep went near a protected point"]);
  assert.equal(wanderer.sheared, undefined);
  // Off the edge of the points' area instead: told apart, as no pen.
  protectNone();
  wanderer.loc = { x: 6, y: 64, z: 0 };
  send({ op: "shear", id: "off" });
  wanderer.loc = { x: R.WINDOW + 5, y: 64, z: 0 };
  loops(2);
  assert.deepEqual([final("off").status, final("off").outcome], ["failed", "the sheep ran past the protected points' area"]);
  sim.overworld.entities = sim.overworld.entities.filter((e) => e !== wanderer);
  protectNone();
  bot.auto = true;
  // Gone mid-walk: a failure, said so.
  sim.overworld.spawnMob("minecraft:sheep", { x: 12, y: 64, z: 0 });
  bot.auto = false;
  send({ op: "shear", id: "gone" });
  sim.overworld.entities = sim.overworld.entities.filter((e) => e.id !== "minecraft:sheep");
  loops(2);
  assert.deepEqual([final("gone").status, final("gone").outcome], ["failed", "the sheep went away"]);
});

test("the bot's home is its last bed and the chests it placed beside it", () => {
  spawn();
  send({ op: "observe", id: "o0" });
  assert.equal(last().obs.home, undefined);
  for (const [l, id] of [[{ x: 9, y: 64, z: 9 }, "minecraft:bed"], [{ x: 3, y: 64, z: 0 }, "minecraft:bed"], [{ x: 5, y: 64, z: 0 }, "minecraft:chest"], [{ x: 20, y: 64, z: 0 }, "minecraft:chest"]]) {
    sim.overworld.setBlockAt(l, id);
  }
  ownBlocks([{ x: 9, y: 64, z: 9 }, "minecraft:bed"], [{ x: 3, y: 64, z: 0 }, "minecraft:bed"], [{ x: 5, y: 64, z: 0 }, "minecraft:chest"], [{ x: 20, y: 64, z: 0 }, "minecraft:chest"]);
  send({ op: "observe", id: "o" });
  assert.deepEqual(last().obs.home, { bed: [3, 64, 0], chests: 1, chest: [5, 64, 0] });
});

test("mine_to digs a stair down to a buried ore, breaks it, picks it up and comes back", () => {
  const bot = spawn();
  sim.overworld.solidGround = true;
  bot.straight = true;
  bot.inventory.setItem(0, new ItemStack("minecraft:stone_pickaxe", 1));
  protectNone();
  const ore = { x: 5, y: 58, z: 2 };
  sim.overworld.setBlockAt(ore, "minecraft:iron_ore");
  send({ op: "mine_to", id: "mt", to: ore });
  for (let i = 0; i < 200 && !final("mt"); i++) loops(1);
  const got = final("mt");
  assert.equal(got.status, "done", JSON.stringify(got));
  assert.deepEqual([got.outcome, got.reached], ["finished", true]);
  assert.equal(sim.overworld.getBlock(ore).typeId, "minecraft:air");
  assert.equal(got.picked.raw_iron, 1);
  assert.deepEqual([Math.floor(bot.location.x), bot.location.y, Math.floor(bot.location.z)], [0, 64, 0]);
});

test("mine_to refuses a block too far or right where it stands, and stops at water like a mine", () => {
  const bot = spawn();
  sim.overworld.solidGround = true;
  bot.straight = true;
  send({ op: "mine_to", id: "np", to: { x: 3, y: 60, z: 0 } });
  assert.match(final("np").why, /protected points weren't sent/);
  protectNone();
  for (const [to, why] of [
    [{ x: 30, y: 60, z: 0 }, /more than 24 blocks away/],
    [{ x: 2, y: 70, z: 0 }, /too steeply above/],
    [{ x: 0, y: 63, z: 0 }, /already at that block/],
  ]) {
    send({ op: "mine_to", id: "r", to });
    assert.match(final("r").why, why);
    sim.logs.length = 0;
  }
  sim.overworld.setBlockAt({ x: 2, y: 62, z: 0 }, "minecraft:water");
  send({ op: "mine_to", id: "w", to: { x: 5, y: 60, z: 0 } });
  for (let i = 0; i < 200 && !final("w"); i++) loops(1);
  assert.equal(final("w").status, "done");
  assert.match(final("w").outcome, /water/);
  assert.equal(final("w").reached, false);
  assert.deepEqual([Math.floor(bot.location.x), bot.location.y, Math.floor(bot.location.z)], [0, 64, 0]);
});

test("mine_to never digs head room with sand or gravel on top, and never digs into a build", () => {
  const setup = () => {
    const bot = spawn();
    sim.overworld.solidGround = true;
    bot.straight = true;
    bot.inventory.setItem(0, new ItemStack("minecraft:stone_pickaxe", 1));
    bot.inventory.setItem(1, new ItemStack("minecraft:stone_shovel", 1));
    protectNone();
    return bot;
  };
  // A stair up from inside a hill: the first dig is over its own head, under gravel.
  let bot = setup();
  for (let x = -1; x <= 4; x++) for (let y = 64; y <= 68; y++) sim.overworld.setBlockAt({ x, y, z: 0 }, "minecraft:stone");
  for (const y of [64, 65]) sim.overworld.setBlockAt({ x: 0, y, z: 0 }, undefined);
  sim.overworld.setBlockAt({ x: 0, y: 67, z: 0 }, "minecraft:gravel");
  send({ op: "mine_to", id: "up", to: { x: 3, y: 65, z: 0 } });
  for (let i = 0; i < 100 && !final("up"); i++) loops(1);
  assert.deepEqual([final("up").outcome, final("up").reached], ["sand or gravel is over the head room", false]);
  assert.equal(sim.overworld.getBlock({ x: 0, y: 66, z: 0 }).typeId, "minecraft:stone");
  send({ op: "despawn", id: "d" });
  sim.overworld = new Dimension();
  sim.logs.length = 0;
  // A chest buried as the target: the natural-blocks rule stops it short.
  bot = setup();
  sim.overworld.setBlockAt({ x: 3, y: 62, z: 0 }, "minecraft:chest");
  send({ op: "mine_to", id: "ch", to: { x: 3, y: 62, z: 0 } });
  for (let i = 0; i < 100 && !final("ch"); i++) loops(1);
  assert.equal(final("ch").reached, false);
  assert.equal(sim.overworld.getBlock({ x: 3, y: 62, z: 0 }).typeId, "minecraft:chest");
  assert.deepEqual([Math.floor(bot.location.x), bot.location.y, Math.floor(bot.location.z)], [0, 64, 0]);
  send({ op: "mine_to", id: "un", to: { x: 0, y: 62, z: 0 } });
  assert.match(final("un").why, /step a block aside/);
});
