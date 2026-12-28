// node --test: the bot pack's bot.js end to end against the fake server and the fake
// server-gametest (plan MINECRAFT_BOT_PLAN §B0, §B1a). Laid out and run by the supervisor's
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
  assert.deepEqual(sim.overworld.commands, ["tickingarea remove jb_bot", "tickingarea add circle 0 64 0 4 jb_bot"]);
  send({ op: "spawn", id: "s2" });
  assert.equal(gametest.spawned.length, 1);
  assert.deepEqual(last(), { ev: "bot", id: "s2", status: "failed", why: "already spawned" });
});

test("the ticking area follows the bot once it nears the edge, and goes with a despawn", () => {
  const bot = spawn();
  bot.location = { x: 40, y: 64, z: 0 };
  loops(1);
  assert.equal(sim.overworld.commands.length, 2);
  bot.location = { x: 50, y: 70, z: 0 };
  loops(1);
  assert.deepEqual(sim.overworld.commands.slice(2), ["tickingarea remove jb_bot", "tickingarea add circle 50 70 0 4 jb_bot"]);
  send({ op: "despawn", id: "d" });
  assert.equal(sim.overworld.commands.at(-1), "tickingarea remove jb_bot");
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

test("a body a script reload left behind is found by its id and removed first", () => {
  const old = { id: "-77", disconnected: false, disconnect() { this.disconnected = true; } };
  world.getEntity = (id) => (id === old.id ? old : undefined);
  world.setDynamicProperty("jb:bot:id", old.id); // the handle is gone, the id isn't
  const bot = spawn();
  assert.equal(old.disconnected, true);
  assert.equal(world.getDynamicProperty("jb:bot:id"), bot.id);
  assert.equal(last().removed, "-77");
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

test("a partial hop bends to each side, then is re-planned shorter, and the third length is stuck", () => {
  const bot = spawn();
  bot.fullPath = false;
  send({ op: "go_to", id: "g", to: { x: 50, z: 0 } });
  loops(4 * R.DETOUR_TURNS.length);
  const n = R.DETOUR_TURNS.length;
  assert.equal(bot.navigations.length, 3 * n);
  assert.deepEqual([0, n, 2 * n].map((i) => bot.navigations[i].x), [16, 8, 4]);
  // The second try at 16 blocks is bent off the straight line.
  assert.notEqual(Math.round(bot.navigations[1].z), 0);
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
  send({ op: "go_to", id: "t", to: { x: 40, z: 0 } });
  for (let t = 0; t < 40 * 5 * 20 + 100 && !final("t"); t += 30) {
    bot.location = { ...bot.location, x: bot.location.x + 0.2 };
    sim.advance(30);
  }
  assert.deepEqual([final("t").outcome, final("t").status], ["timeout", "failed"]);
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
  assert.equal(last().status, "running");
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
  assert.equal(last().status, "running");
  loops(30);
  const done = final("c");
  assert.deepEqual(strip(done), {
    ev: "bot", id: "c", status: "done", outcome: "count reached", block: "oak_log", broken: 2, count: 2, picked: { oak_log: 2 },
  });
  assert.equal(sim.overworld.getBlock({ x: 20, y: 64, z: 23 }).typeId, "minecraft:oak_log");
  assert.equal(done.obs.inv.diamond, undefined);
  assert.ok(sim.overworld.entities.some((e) => e.item?.typeId === "minecraft:diamond"));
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
  assert.equal(last().obs.inv.oak_planks, 7);
  send({ op: "craft", id: "f", item: "furnace", count: 1 });
  assert.match(last().why, /missing 8 cobble \(has 0\)/);
  send({ op: "craft", id: "d", item: "diamond_pickaxe", count: 1 });
  assert.equal(last().why, "no recipe for diamond_pickaxe");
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
  assert.equal(last().status, "running");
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
  assert.equal(last().status, "running");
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
  assert.deepEqual(strip(last()), { ev: "bot", id: "r", status: "done", died_at: { x: 5, y: 64, z: 1 }, restored: 0 });
  sim.flush();
  assert.equal(bot.respawned, 1);
  assert.equal(bot.inventory.getItem(0), undefined);
  send({ op: "respawn", id: "r2" });
  assert.equal(last().why, "the bot isn't dead");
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
  bot.isValid = false;
  loops(1);
  assert.equal(sim.overworld.commands.at(-1), "tickingarea remove jb_bot");
  loops(2);
  assert.equal(sim.overworld.commands.filter((c) => c.startsWith("tickingarea remove")).length, 2);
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
