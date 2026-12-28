// node --test: the bot pack's pure rules (jbrain-bot/scripts/bot_rules.js, plan
// MINECRAFT_BOT_PLAN §B0). The supervisor's test_minecraft_jbrain_bot.py runs this file.
import assert from "node:assert/strict";
import { test } from "node:test";
import * as r from "../jbrain-bot/scripts/bot_rules.js";

test("a message names a known op and a safe id, and go_to a point inside the world", () => {
  assert.deepEqual(r.parseBot('{"op":"observe","id":"a1"}'), { op: "observe", id: "a1" });
  assert.deepEqual(r.parseBot('{"op":"go_to","id":"g","to":{"x":1,"y":64,"z":-3}}'), {
    op: "go_to", id: "g", to: { x: 1, y: 64, z: -3 },
  });
  assert.deepEqual(r.parseBot('{"op":"spawn","id":"s","at":{"x":0,"y":70,"z":0}}').at, { x: 0, y: 70, z: 0 });
  for (const bad of [
    "nope", "[1]", '{"op":"observe"}', '{"op":"observe","id":"a b"}', `{"op":"observe","id":"${"x".repeat(41)}"}`,
    '{"op":"collect","id":"a"}', '{"op":"go_to","id":"a"}', '{"op":"go_to","id":"a","to":{"x":"1","y":2,"z":3}}',
    '{"op":"go_to","id":"a","to":{"x":40000000,"y":64,"z":0}}', '{"op":"go_to","id":"a","to":{"x":0,"y":999,"z":0}}',
  ]) {
    assert.throws(() => r.parseBot(bad), Error, bad);
  }
});

test("a refusal still answers with the id it was given, when that id is safe", () => {
  assert.equal(r.idOf('{"op":"dance","id":"k9"}'), "k9");
  assert.equal(r.idOf('{"id":"evil\\nline"}'), null);
  assert.equal(r.idOf("not json"), null);
});

test("only the server console drives the bot", () => {
  const S = { Server: "Server", Block: "Block", Entity: "Entity", NPCDialogue: "NPCDialogue" };
  assert.equal(r.fromServer({ sourceType: "Server" }, S), true);
  for (const s of ["Block", "Entity", "NPCDialogue", undefined]) assert.equal(r.fromServer({ sourceType: s }, S), false);
});

test("nothing logged can break the console line", () => {
  const line = r.botLine("i", "failed", { why: "a\r\nb", obs: { "k\n": ["x\ry"] } });
  assert.deepEqual(line, { ev: "bot", id: "i", status: "failed", why: "a  b", obs: { "k ": ["x y"] } });
  assert.equal(r.botLine(undefined, "refused").id, null);
  assert.equal(r.clean("a\u0085b\u2028c\u2029d"), "a b c d");
});

test("a walk arrives, gets stuck when it stops gaining, or times out", () => {
  const to = { x: 20, y: 64, z: 0 };
  let w = r.walkStart(to, { x: 0, y: 64, z: 0 }, 0);
  let s = r.walkStep(w, { x: 5, y: 64, z: 0 }, 10);
  assert.equal(s.outcome, null);
  w = s.walk;
  assert.equal(w.mark, 10);
  assert.equal(r.walkStep(w, { x: 5.1, y: 64, z: 0 }, 10 + r.STUCK_TICKS - 1).outcome, null);
  assert.equal(r.walkStep(w, { x: 5.1, y: 64, z: 0 }, 10 + r.STUCK_TICKS).outcome, "stuck");
  assert.equal(r.walkStep(w, { x: 18.5, y: 64, z: 0 }, 50).outcome, "arrived");
  assert.equal(r.walkStep(w, { x: 10, y: 64, z: 0 }, r.GO_TO_TICKS).outcome, "timeout");
});

test("an observation is one capped line: position, health, counted inventory", () => {
  const obs = r.observation({
    pos: { x: 1.04, y: 64, z: -2.26 }, dim: "minecraft:overworld", health: 18.5, maxHealth: 20,
    items: [{ typeId: "minecraft:oak_log", amount: 4 }, { typeId: "minecraft:dirt", amount: 2 },
      { typeId: "minecraft:oak_log", amount: 2 }],
  });
  assert.equal(obs, "pos 1 64 -2.3 overworld; health 18.5/20; inventory: oak_log x6, dirt x2");
  const empty = r.observation({ pos: { x: 0, y: 0, z: 0 }, dim: "x", health: 1, maxHealth: 20, items: [] });
  assert.match(empty, /inventory: empty$/);
  const many = Array.from({ length: 300 }, (_, i) => ({ typeId: `minecraft:item_${i}\n`, amount: 1 }));
  const big = r.observation({ pos: { x: 0, y: 0, z: 0 }, dim: "x", health: 1, maxHealth: 20, items: many });
  assert.equal(big.length, r.OBS_MAX);
  assert.ok(!/[\r\n]/.test(big) && big.endsWith("..."));
});
