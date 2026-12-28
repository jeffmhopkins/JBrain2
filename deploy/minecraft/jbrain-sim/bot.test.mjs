// node --test: the bot pack's bot.js end to end against the fake server and the fake
// server-gametest (plan MINECRAFT_BOT_PLAN §B0). Laid out and run by the supervisor's
// test_minecraft_jbrain_bot.py, which copies the pack to ./bot.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { sim, world } from "@minecraft/server";
import { gametest } from "@minecraft/server-gametest";
import { CHECK_TICKS, GO_TO_TICKS, STUCK_TICKS } from "./bot/scripts/bot_rules.js";

world.getDimension = () => sim.overworld;
await import("./bot/scripts/bot.js");

const send = (msg, source) => sim.scriptevent("jb:bot", JSON.stringify(msg), source);
const lines = () =>
  sim.logs.filter((l) => l.startsWith("[jbrain] ")).map((l) => JSON.parse(l.slice(9)));
const last = () => lines().at(-1);

beforeEach(() => {
  send({ op: "despawn", id: "cleanup" });
  sim.reset();
  gametest.spawned.length = 0;
});

test("spawn makes one survival JB-Bot at the world spawn and records its entity id", () => {
  send({ op: "spawn", id: "s1" });
  const [bot] = gametest.spawned;
  assert.equal(bot.name, "JB-Bot");
  assert.equal(bot.gameMode, "Survival");
  assert.deepEqual(bot.location, { x: 0, y: 64, z: 0 });
  assert.equal(world.getDynamicProperty("jb:bot:id"), bot.id);
  assert.deepEqual(last(), { ev: "bot", id: "s1", status: "done", entity: bot.id, at: { x: 0, y: 64, z: 0 } });
  send({ op: "spawn", id: "s2" });
  assert.equal(gametest.spawned.length, 1);
  assert.deepEqual(last(), { ev: "bot", id: "s2", status: "failed", why: "already spawned" });
});

test("spawn takes a given block, and despawn disconnects the bot and forgets its id", () => {
  send({ op: "spawn", id: "s", at: { x: 10, y: 70, z: -4 } });
  const [bot] = gametest.spawned;
  assert.deepEqual(bot.location, { x: 10, y: 70, z: -4 });
  send({ op: "despawn", id: "d" });
  assert.equal(bot.disconnected, true);
  assert.equal(world.getDynamicProperty("jb:bot:id"), undefined);
  assert.equal(last().status, "done");
  send({ op: "despawn", id: "d2" });
  assert.deepEqual(last(), { ev: "bot", id: "d2", status: "failed", why: "no bot" });
});

test("a body a script reload left behind is found by its id and removed first", () => {
  const old = { id: "-77", disconnected: false, disconnect() { this.disconnected = true; } };
  world.getEntity = (id) => (id === old.id ? old : undefined);
  world.setDynamicProperty("jb:bot:id", old.id); // the handle is gone, the id isn't
  send({ op: "spawn", id: "s" });
  assert.equal(old.disconnected, true);
  const [bot] = gametest.spawned;
  assert.equal(world.getDynamicProperty("jb:bot:id"), bot.id);
  assert.equal(last().removed, "-77");
  delete world.getEntity;
});

test("a bot whose recorded id isn't its own is no bot: the name or a tag never counts", () => {
  send({ op: "spawn", id: "s" });
  world.setDynamicProperty("jb:bot:id", "someone-else");
  send({ op: "observe", id: "o" });
  assert.deepEqual(last(), { ev: "bot", id: "o", status: "failed", why: "no bot" });
});

test("go_to navigates, then reports arrived once within reach", () => {
  send({ op: "spawn", id: "s" });
  const [bot] = gametest.spawned;
  send({ op: "go_to", id: "g", to: { x: 30, y: 64, z: 0 } });
  assert.deepEqual(bot.navigations, [{ x: 30, y: 64, z: 0 }]);
  assert.deepEqual(last(), { ev: "bot", id: "g", status: "running", full_path: true });
  send({ op: "go_to", id: "g2", to: { x: 1, y: 64, z: 0 } });
  assert.deepEqual(last(), { ev: "bot", id: "g2", status: "failed", why: "busy with g" });
  bot.location = { x: 15, y: 64, z: 0 };
  sim.advance(CHECK_TICKS);
  assert.equal(last().id, "g2"); // still walking: nothing new
  bot.location = { x: 29, y: 64, z: 0 };
  sim.advance(CHECK_TICKS);
  assert.deepEqual(last(), { ev: "bot", id: "g", status: "done", outcome: "arrived", at: { x: 29, y: 64, z: 0 } });
  assert.equal(bot.stopped, 1);
});

test("go_to reports stuck when the bot stops gaining ground, and timeout at the cap", () => {
  send({ op: "spawn", id: "s" });
  const [bot] = gametest.spawned;
  bot.fullPath = false;
  send({ op: "go_to", id: "g", to: { x: 50, y: 64, z: 0 } });
  assert.equal(last().full_path, false);
  sim.advance(STUCK_TICKS + CHECK_TICKS);
  assert.equal(last().outcome, "stuck");
  assert.equal(last().status, "failed");
  send({ op: "go_to", id: "t", to: { x: 900, y: 64, z: 0 } });
  for (let t = 0; t < GO_TO_TICKS; t += CHECK_TICKS) {
    bot.location = { ...bot.location, x: bot.location.x + 0.6 };
    sim.advance(CHECK_TICKS);
  }
  assert.deepEqual([last().id, last().outcome], ["t", "timeout"]);
});

test("a despawn mid-walk ends the walk without a stale report", () => {
  send({ op: "spawn", id: "s" });
  send({ op: "go_to", id: "g", to: { x: 50, y: 64, z: 0 } });
  send({ op: "despawn", id: "d" });
  sim.advance(STUCK_TICKS + CHECK_TICKS);
  assert.equal(last().id, "d");
});

test("observe reports position, health and the counted inventory", async () => {
  const { ItemStack } = await import("@minecraft/server");
  send({ op: "spawn", id: "s" });
  const [bot] = gametest.spawned;
  bot.health.currentValue = 17;
  bot.inventory.setItem(0, new ItemStack("minecraft:oak_log", 3));
  bot.inventory.setItem(5, new ItemStack("minecraft:oak_log", 2));
  send({ op: "observe", id: "o" });
  assert.deepEqual(last(), {
    ev: "bot", id: "o", status: "done",
    obs: "pos 0 64 0 overworld; health 17/20; inventory: oak_log x5",
  });
});

test("only the server console drives the bot, and a bad message is refused by id", () => {
  for (const source of ["Block", "Entity", "NPCDialogue"]) {
    send({ op: "spawn", id: "x" }, source);
    assert.deepEqual(last(), { ev: "bot", id: null, status: "refused", why: "only the server console drives the bot" });
  }
  assert.equal(gametest.spawned.length, 0);
  send({ op: "collect", id: "c" });
  assert.deepEqual(last(), { ev: "bot", id: "c", status: "refused", why: "unknown op" });
  sim.scriptevent("jb:bot", "{not json");
  assert.deepEqual(last(), { ev: "bot", id: null, status: "refused", why: "not JSON" });
  const before = sim.logs.length;
  sim.scriptevent("jb:other", "{}");
  assert.equal(sim.logs.length, before); // another pack's event isn't this pack's to answer
  assert.ok(sim.logs.every((l) => !/[\r\n]/.test(l)));
});
