// The bot's standing routine (routine.js, §B2b step 3): the policy as a pure function of
// an observation and what each outcome teaches it. The same cases as the backend's
// test_minecraft_routine.py, whose Python policy runs a pack from before the plan op.
import { test } from "node:test";
import assert from "node:assert/strict";
import * as r from "../jbrain-bot/scripts/routine.js";

// Lit: its torches have their own tests.
// Lit round too: the ring outside the wall.
const RING = [[1, 0], [0, 1], [-1, 0], [0, -1], [1, 1], [-1, -1], [1, -1], [-1, 1]].map(([i, j]) => [100 + 8 * i, 200 + 8 * j]);
const HOME = { bed: [100, 64, 200], chests: 1, torches: 2, lit: RING };
const DAY = { tick: 1000 };
const DUSK = { tick: 11500 };
const NIGHT = { tick: 15000 };
const obs = (kw = {}) => ({ pos: { x: 101.5, y: 64, z: 201.5 }, inv: { stone_pickaxe: 1 }, time: DAY, home: HOME, ...kw });
// The home's wall has its own tests: elsewhere the ground at HOME refused one.
const state = (kw = {}) => ({ ...r.freshState(), wall_refused: "100,64,200", ...kw });
const brief = (s) => ({ verb: s.verb, args: s.args, why: s.why });

test("the clock reads as day, dusk and night", () => {
  assert.deepEqual([0, 10999, 11000, 12542, 23459, 23460, 24000 + 13000].map(r.phase), ["day", "day", "dusk", "night", "night", "day", "night"]);
});

test("dead respawns, and no home stops", () => {
  assert.equal(r.decide({ dead: true }, state()).verb, "respawn");
  assert.deepEqual(brief(r.decide(obs({ home: null }), state({ shear_tries: 8, sheep_days: 2 }))).verb, "stop");
  assert.match(r.decide(obs({ home: null }), state({ shear_tries: 8, sheep_days: 2 })).why, /^the bot has no home: give it a bed, or place it one/);
});

test("by day each mine walks to its own lane and mines away from home", () => {
  const st = state();
  let s = r.decide(obs(), st);
  assert.deepEqual([s.verb, s.args, s.site], ["go_to", { x: 100.5, z: 194.5 }, 0]);
  r.learn(s, { status: "done", outcome: "arrived" }, st);
  s = r.decide(obs(), st);
  assert.deepEqual([s.verb, s.args], ["strip_mine", { dir: "north", down: 45, length: r.MINE_LENGTH, branch_every: r.BRANCH_EVERY, branch_len: r.BRANCH_LEN }]);
  r.learn(s, { status: "done", outcome: "finished" }, st);
  s = r.decide(obs(), st);
  assert.deepEqual([s.verb, s.args, s.site], ["go_to", { x: 100.5, z: 206.5 }, 1]);
  r.learn(s, { status: "done", outcome: "arrived" }, st);
  assert.equal(r.decide(obs(), st).args.dir, "south");
  const starts = [...Array(10).keys()].map((n) => r.site([0, 64, 0], n));
  assert.deepEqual(starts.map((p) => p.x), [0, 0, 11, 11, -11, -11, 22, 22, -22, -22]);
  assert.deepEqual(starts.map((p) => p.z), [-6, 6, -6, 6, -6, 6, -6, 6, -6, 6]);
  const at = state({ at_site: 0 });
  assert.equal(r.decide(obs({ pos: { x: 101.5, y: 100, z: 201.5 } }), at).args.down, 45);
  assert.equal(r.decide(obs({ pos: { x: 101.5, y: 10, z: 201.5 } }), at).args.down, 0);
});

test("ores a mine saw are dug to before the next mine", () => {
  const st = state();
  const mine = r.step("strip_mine", {}, { start: { x: 1, y: 30, z: 20 } });
  const ores = [
    { block: "iron_ore", at: { x: 1, y: 20, z: 2 } },
    { block: "copper_ore", at: { x: 2, y: 20, z: 2 } },
    { block: "coal_ore", at: { x: 3, y: 20, z: 2 } },
    // Past the pack's reach from the mine's start: across, down, up, steep, beneath.
    { block: "iron_ore", at: { x: 26, y: 20, z: 20 } },
    { block: "iron_ore", at: { x: 1, y: -19, z: 22 } },
    { block: "iron_ore", at: { x: 1, y: 39, z: 2 } },
    { block: "iron_ore", at: { x: 2, y: 33, z: 21 } },
    { block: "iron_ore", at: { x: 1, y: 28, z: 20 } },
    { block: "gold_ore", at: "nowhere" },
  ];
  r.learn(mine, { status: "done", outcome: "finished", broken: 90, ores }, st);
  assert.deepEqual([st.mines, st.blocks], [1, 90]);
  assert.deepEqual(st.ores.map((o) => o.block), ["iron_ore", "coal_ore"]);
  const next = r.decide(obs({ pos: { x: 1.5, y: 30, z: 20.5 } }), st);
  assert.deepEqual([next.verb, next.args], ["mine_to", { x: 1, y: 20, z: 2 }]);
  r.learn(next, { status: "done", reached: true, broken: 12 }, st);
  assert.deepEqual([st.ores_dug, st.blocks, st.ores.length], [1, 102, 1]);
  r.learn(next, { status: "refused", why: "protected" }, st);
  assert.deepEqual([st.fails, st.ores.length], [0, 0]);
});

test("dusk sends it home to put things away and night to bed, a mob about no fault", () => {
  const st = state();
  let s = r.decide(obs({ time: DUSK, pos: { x: 140, y: 64, z: 200 } }), st);
  assert.deepEqual([s.verb, s.args], ["go_to", { x: 100.5, y: 64, z: 200.5 }]);
  s = r.decide(obs({ time: DUSK }), st);
  assert.deepEqual([s.verb, s.args], ["deposit", { items: "all_but_kit" }]);
  r.learn(s, { status: "done" }, st);
  assert.equal(r.decide(obs({ time: DUSK }), st).verb, "wait");
  s = r.decide(obs({ time: NIGHT }), st);
  assert.equal(s.verb, "sleep");
  r.learn(s, { status: "refused", why: "a hostile mob is within 8 blocks" }, st);
  assert.deepEqual([st.fails, st.pause, st.hole_next], [0, true, true]);
  st.pause = false;
  assert.equal(r.decide(obs({ time: NIGHT }), st).verb, "hole_up");
  r.learn(s, { status: "failed", why: "the game didn't let it sleep" }, st);
  assert.equal(st.fails, 1);
});

test("full chests stop it, and a blip is tried again", () => {
  let st = state({ full: true });
  r.learn(r.step("deposit"), { status: "failed", why: "the chest is full" }, st);
  assert.equal(r.decide(obs(), st).why, "the chests are full: give the home another chest");
  st = state({ full: true });
  r.learn(r.step("deposit"), { status: "failed", why: "no answer from the pack" }, st);
  assert.deepEqual([st.halt, st.fails], ["", 1]);
  assert.equal(r.decide(obs(), st).verb, "deposit");
});

test("without a pickaxe it takes one from its chest or makes one", () => {
  const st = state();
  const bare = obs({ inv: {} });
  for (const kind of r.PICKAXES) {
    const s = r.decide(bare, st);
    assert.deepEqual([s.verb, s.args], ["withdraw", { item: kind, count: 1 }]);
    r.learn(s, { status: "failed", why: `no ${kind} in its chest` }, st);
  }
  // Then what one is made of, put away at dusk with the rest (trial 27).
  for (const kind of ["stick", "cobblestone", "cobbled_deepslate"]) {
    const s = r.decide(bare, st);
    assert.deepEqual([s.verb, s.args], ["withdraw", { item: kind, count: 3 }]);
    r.learn(s, { status: "failed", why: `no ${kind} in its chest` }, st);
  }
  assert.equal(st.fails, 0);
  // Nothing at all to make one from: a tree by home first, for a wooden one.
  assert.deepEqual(r.decide(bare, st).args, { block: "oak_log", count: 2 });
  const tabled = { ...HOME, table: HOME.bed };
  st.armor_done = true;
  assert.deepEqual(r.decide(obs({ home: tabled, inv: { cobblestone: 3, stick: 2 } }), st).args, { item: "stone_pickaxe", count: 1 });
  // Ingots from the chest: iron, which iron ore wants.
  assert.deepEqual(r.decide(obs({ home: tabled, inv: { cobblestone: 3, stick: 2, iron_ingot: 3 } }), st).args, { item: "iron_pickaxe", count: 1 });
  // No table at home: one made from planks and set down, once a day.
  assert.deepEqual(r.decide(obs({ inv: { cobblestone: 3, stick: 2, oak_planks: 4 } }), st).args, { item: "crafting_table", count: 1 });
  const put = r.decide(obs({ inv: { cobblestone: 3, stick: 2, crafting_table: 1 } }), st);
  assert.deepEqual([put.verb, put.args.block], ["place", "crafting_table"]);
  r.learn(put, { status: "done" }, st);
  assert.equal(r.decide(obs({ inv: { cobblestone: 3, stick: 2, crafting_table: 1 } }), st).verb, "stop");
  // Short of sticks with cobblestone to spare: planks, then a log, then a tree by home.
  assert.deepEqual(r.decide(obs({ inv: { cobblestone: 3, birch_planks: 2 } }), st).args, { item: "stick", count: 4 });
  assert.deepEqual(r.decide(obs({ inv: { cobblestone: 3, spruce_log: 1 } }), st).args, { item: "spruce_planks", count: 4 });
  const woodless = obs({ inv: { cobblestone: 3 } });
  // Logs broken but none picked up: that kind counts as looked for.
  const lost = r.decide(woodless, st);
  r.learn(lost, { status: "done", broken: 2, picked: { oak_log: 0 } }, st);
  assert.equal(r.decide(woodless, st).args.block, "spruce_log");
  st.wood_tried = [];
  // A wood craft doesn't send it back to the chest for pickaxes it hasn't.
  const planked = r.decide(obs({ inv: { cobblestone: 3, oak_log: 1 } }), st);
  r.learn(planked, { status: "done" }, st);
  assert.equal(st.withdrawn.length, r.PICKAXES.length + 3);
  for (const w of r.WOODS) {
    const s = r.decide(woodless, st);
    assert.deepEqual([s.verb, s.args], ["collect", { block: `${w}_log`, count: 2 }]);
    r.learn(s, { status: "failed", outcome: "none in reach" }, st);
  }
  assert.equal(st.fails, 0);
  // None by home: out on a line to trees, a few legs a day, and what's found there is cut
  // there, not walked home first.
  const out = r.decide(woodless, st);
  assert.deepEqual([out.verb, out.wood_roam], ["go_to", true]);
  r.learn(out, { status: "done", outcome: "arrived" }, st);
  const away = { ...woodless, pos: { x: woodless.pos.x - r.WOOD_ROAM, y: 64, z: woodless.pos.z } };
  assert.deepEqual(r.decide(away, st).args, { block: "oak_log", count: 2 });
  // Late in the day, a leg whose walk back wouldn't fit before dusk isn't started.
  st.wood_tried = [...r.WOODS];
  assert.equal(r.decide({ ...woodless, time: { tick: 11000 - 2 * 2 * r.WOOD_ROAM * r.WALK_BLOCK_TICKS + 200 } }, st).verb, "stop");
  st.wood_tried = [];
  st.wood_roams = r.PICK_WOOD_ROAMS;
  assert.equal(r.decide(woodless, st).verb, "collect");
  st.wood_tried = [...r.WOODS];
  assert.equal(r.decide(woodless, st).verb, "stop");
  // A night's sleep: tomorrow's legs.
  const heading = st.wood_heading;
  r.learn(r.step("sleep"), { status: "done" }, st);
  assert.equal(st.wood_roams, 0);
  assert.equal(st.wood_heading, (heading + 1) % 4);
  st.wood_tried = [...r.WOODS];
  st.armor_done = true;
  // With no cobblestone, a wooden one: three more planks for its head first.
  const bareTable = { ...HOME, table: HOME.bed };
  assert.deepEqual(r.decide(obs({ home: bareTable, inv: { stick: 2, oak_planks: 3 } }), st).args, { item: "wooden_pickaxe", count: 1 });
  assert.deepEqual(r.decide(obs({ home: bareTable, inv: { stick: 2, oak_planks: 2, oak_log: 1 } }), st).args, { item: "oak_planks", count: 4 });
  // A table six blocks from the bed: walked to, and the pickaxe made there, not sent home.
  const farTable = { ...HOME, table: [HOME.bed[0] + 1, HOME.bed[1] + 1, HOME.bed[2] + 5] };
  const kit = { stick: 3, oak_planks: 5, wooden_sword: 1 };
  assert.deepEqual(r.decide(obs({ home: farTable, inv: kit }), st).args, { x: farTable.table[0] + 0.5, y: farTable.table[1], z: farTable.table[2] + 0.5 });
  const atTable = { x: farTable.table[0] + 0.5, y: farTable.table[1], z: farTable.table[2] - 0.5 };
  assert.deepEqual(r.decide(obs({ home: farTable, inv: kit, pos: atTable }), st).args, { item: "wooden_pickaxe", count: 1 });
  // A table carried while the home has one stays carried.
  assert.deepEqual(r.decide(obs({ home: bareTable, inv: { stick: 2, crafting_table: 1, oak_log: 1 } }), st).args, { item: "oak_planks", count: 4 });
  // Deepslate cobble makes a stone one too.
  assert.deepEqual(r.decide(obs({ home: bareTable, inv: { stick: 2, cobbled_deepslate: 3 } }), st).args, { item: "stone_pickaxe", count: 1 });
  // A wooden one in hand, and the stone for better: it's made at home.
  assert.deepEqual(r.decide(obs({ home: bareTable, inv: { wooden_pickaxe: 1, stick: 2, cobblestone: 3 } }), st).args, { item: "stone_pickaxe", count: 1 });
  assert.notDeepEqual(r.decide(obs({ home: bareTable, inv: { wooden_pickaxe: 1, stone_pickaxe: 1, stick: 2, cobblestone: 3 } }), st).args, { item: "stone_pickaxe", count: 1 });
  const up = r.decide(obs({ home: bareTable, inv: { wooden_pickaxe: 1, stick: 2, cobblestone: 3 } }), st);
  const before = st.fails;
  r.learn(up, { status: "failed", why: "no room in the pack" }, st);
  assert.equal(st.fails, before);
  assert.notDeepEqual(r.decide(obs({ home: bareTable, inv: { wooden_pickaxe: 1, stick: 2, cobblestone: 3 } }), st).args, { item: "stone_pickaxe", count: 1 });
});

test("winding down goes home, puts away and stops", () => {
  const st = state();
  assert.equal(r.decide(obs({ pos: { x: 150, y: 64, z: 150 } }), st, true).verb, "go_to");
  assert.equal(r.decide(obs(), st, true).verb, "deposit");
  st.stored_tonight = true;
  assert.equal(r.decide(obs(), st, true).why, "the time is up: home, things put away");
});

test("a site it can't walk to is skipped for the next, no fault, a few in a row", () => {
  const st = state();
  r.decide(obs(), st);
  const first = r.decide(obs(), st);
  assert.deepEqual([first.verb, first.site], ["go_to", 0]);
  r.learn(first, { status: "failed", outcome: "stuck", at: { x: 95, y: HOME.bed[1], z: 205 } }, st);
  assert.deepEqual([st.fails, st.sites_skipped], [0, 1]);
  const next = r.decide(obs(), st);
  assert.deepEqual([next.verb, next.site], ["go_to", 1]);
  // Cut short by a reflex: the same site again, by the interrupt's own count.
  r.learn(next, { status: "failed", outcome: "interrupted: a zombie hurt the bot, fighting back" }, st);
  assert.equal(st.sites_skipped, 1);
  // Past SITE_WALK_SKIPS in a row, each is a fault; a mine done starts them over.
  for (let i = 1; i < r.SITE_WALK_SKIPS; i++) r.learn(r.step("go_to", { x: 1, z: 1 }, { site: 1 + i }), { status: "failed", outcome: "stuck" }, st);
  assert.deepEqual([st.fails, st.sites_skipped], [0, r.SITE_WALK_SKIPS]);
  r.learn(r.step("go_to", { x: 1, z: 1 }, { site: 9 }), { status: "failed", outcome: "stuck" }, st);
  assert.equal(st.fails, 1);
  r.learn(r.step("strip_mine", { dir: "north" }), { status: "done", outcome: "length reached", broken: 20 }, st);
  assert.equal(st.site_walks_failed, 0);
});

test("a site walk that ends in a cave far under home's level skips that site", () => {
  const st = state();
  r.decide(obs(), st);
  assert.deepEqual(st.home, HOME.bed);
  const walk = r.step("go_to", { x: 90.5, z: 211.5 }, { site: 0 });
  r.learn(walk, { status: "done", outcome: "arrived", at: { x: 90.5, y: HOME.bed[1] - r.SITE_BELOW - 1, z: 211.5 } }, st);
  assert.deepEqual([st.at_site, st.mines, st.sites_skipped], [-1, 0, 1]);
  // Out by the walk home first, to home's height; then the next site.
  const out = r.decide(obs({ pos: { x: 90.5, y: 50, z: 211.5 } }), st);
  assert.deepEqual([out.verb, out.args.y, out.cave], ["go_to", HOME.bed[1], true]);
  r.learn(out, { status: "done", outcome: "arrived", at: { x: 100.5, y: HOME.bed[1], z: 200.5 } }, st);
  const next = r.decide(obs(), st);
  assert.deepEqual([next.verb, next.site], ["go_to", 1]);
  assert.deepEqual([next.args.x, next.args.z], [r.site(HOME.bed, 1).x + 0.5, r.site(HOME.bed, 1).z + 0.5]);
  // A cave it can't climb out of stops the run, saying so.
  const st3 = state({ fails: 2 });
  r.decide(obs(), st3);
  r.learn(walk, { status: "done", outcome: "arrived", at: { x: 90.5, y: 40, z: 211.5 } }, st3);
  for (let i = 0; i < r.CAVE_TRIES; i++) {
    const w = r.decide(obs({ pos: { x: 90.5, y: 40, z: 211.5 } }), st3);
    assert.equal(w.cave, true);
    r.learn(w, { status: "failed", outcome: "stuck", at: { x: 90.5, y: 40, z: 211.5 } }, st3);
  }
  // Its own count: the walks' faults (which stop the run first) aren't spent.
  assert.equal(st3.fails, 2);
  assert.match(r.decide(obs({ pos: { x: 90.5, y: 40, z: 211.5 } }), st3).why, /fell into a cave by its mine site/);
  // On ground a little lower, it mines there.
  const st2 = state();
  r.decide(obs(), st2);
  r.learn(walk, { status: "done", outcome: "arrived", at: { x: 90.5, y: HOME.bed[1] - 3, z: 211.5 } }, st2);
  assert.deepEqual([st2.at_site, st2.mines], [0, 0]);
});

test("a reflex cut is waited out, a dig cut underground climbs out first, and too many stop it", () => {
  const st = state({ at_site: 0 });
  const cut = { status: "failed", why: "interrupted: a creeper is close, getting away", broken: 6, way_out: true };
  r.learn(r.step("strip_mine", {}, { start: { x: 1, y: 64, z: 1 } }), cut, st);
  assert.deepEqual([st.pause, st.at_site, st.leave, st.mines, st.blocks, st.fails], [true, -1, true, 1, 6, 0]);
  assert.equal(r.decide(obs(), st).verb, "leave_mine");
  const st2 = state();
  for (let i = 0; i < r.INTERRUPTS_MAX; i++) r.learn(r.step("go_to"), { status: "failed", why: "interrupted: hungry, eating" }, st2);
  assert.match(r.decide(obs(), st2).why, /^reflexes keep cutting in/);
});

test("a late ore trip goes home without the walk to the mine, and one no day could fit is dropped", () => {
  const start = { x: 130, y: 64, z: 201 };
  const st = state({ ores: [{ block: "coal_ore", at: { x: 131, y: 20, z: 206 } }], ores_from: start });
  const late = { tick: 8000 };
  const home = r.decide(obs({ time: late, pos: { x: 130.5, y: 64, z: 201.5 } }), st);
  assert.equal(home.verb, "go_to");
  assert.notEqual(home.why, r.BACK_TO_MINE);
  assert.equal(r.decide(obs({ time: late }), st).why, "too late in the day for an ore trip");
  const st2 = state();
  const near = { block: "iron_ore", at: { x: 131, y: 20, z: 205 } };
  const far = { block: "iron_ore", at: { x: 150, y: 16, z: 225 } };
  r.learn(r.step("strip_mine", {}, { start }), { status: "done", ores: [far, near] }, st2);
  assert.deepEqual(st2.ores, [near]);
});

test("a death with its things lying goes back for them once, by day", () => {
  const st = state();
  r.learn(r.step("respawn"), { status: "done", drops: 5 }, st);
  assert.equal(r.decide(obs(), st).verb, "recover");
  r.learn(r.step("recover"), { status: "done", recovered: 5, way_out: true }, st);
  assert.deepEqual([st.recover, st.leave], [false, true]);
  const st2 = state();
  r.learn(r.step("respawn"), { status: "done", drops: 3 }, st2);
  assert.notEqual(r.decide(obs({ time: NIGHT }), st2).verb, "recover");
  assert.equal(st2.recover, false);
});

test("walks in a row with nothing else stop it, dying again and again stops it, and a moved bed stops it", () => {
  const st = state();
  for (let i = 0; i < r.WALKS_MAX; i++) r.learn(r.step("go_to", { x: 1, z: 1 }, { why: r.BACK_TO_MINE }), { status: "done" }, st);
  assert.match(st.halt, /^it walked 12 times in a row/);
  const st2 = state();
  for (let i = 0; i < r.DEATHS_MAX; i++) r.learn(r.step("respawn"), { status: "done" }, st2);
  assert.match(r.decide(obs(), st2).why, /^it died 4 times/);
  const st3 = state();
  r.decide(obs(), st3);
  assert.match(r.decide(obs({ home: { bed: [140, 64, 200], chests: 1 } }), st3).why, /^its bed at \[100, 64, 200\] is gone/);
});

test("nothing is decided while a reflex has the body, and every stair opens away from home", () => {
  assert.deepEqual(brief(r.decide(obs({ running: "flee" }), state())), { verb: "wait", args: {}, why: "the bot is busy (flee)" });
  // North mines open east of the start at 1 and west at 2; south mines the other way.
  assert.equal(r.stairs(45, 0, 0), 45);
  assert.equal(r.stairs(45, 0, -11), 42);
  assert.equal(r.stairs(45, 1, 11), 42);
  assert.equal(r.stairs(1, 1, 11), 0);
});

test("mornings at home go to iron armor, from the chest's raw iron, before mining", () => {
  const home = { ...HOME, table: [102, 64, 200], furnace: [98, 64, 200] };
  const at = (inv, kw = {}) => obs({ home, inv: { stone_pickaxe: 1, ...inv }, ...kw });
  const st = state();
  // The whole set's worth, once each kind: ingots put away, then raw iron, then coal.
  let s = r.decide(at({}), st);
  assert.deepEqual([s.verb, s.args, s.armor], ["withdraw", { item: "iron_ingot", count: 24 }, true]);
  r.learn(s, { status: "failed", why: "no iron_ingot in the chest" }, st);
  assert.equal(st.fails, 0);
  s = r.decide(at({}), st);
  assert.deepEqual([s.verb, s.args], ["withdraw", { item: "raw_iron", count: 24 }]);
  r.learn(s, { status: "done", item: "raw_iron", count: 15 }, st);
  s = r.decide(at({ raw_iron: 15 }), st);
  assert.deepEqual([s.verb, s.args], ["withdraw", { item: "coal", count: 4 }]);
  r.learn(s, { status: "done" }, st);
  s = r.decide(at({ raw_iron: 15, coal: 2 }), st);
  assert.deepEqual([s.verb, s.args], ["smelt", { item: "raw_iron", count: 8 }]);
  r.learn(s, { status: "done", made: 8 }, st);
  s = r.decide(at({ iron_ingot: 8, raw_iron: 7, coal: 1 }), st);
  assert.deepEqual([s.verb, s.args], ["craft", { item: "iron_chestplate", count: 1 }]);
  r.learn(s, { status: "done" }, st);
  // Made but not yet put on: that slot is done all the same, and the leggings follow.
  s = r.decide(at({ iron_chestplate: 1, raw_iron: 7, coal: 1 }), st);
  assert.deepEqual([s.verb, s.args], ["smelt", { item: "raw_iron", count: 7 }]);
  r.learn(s, { status: "busy with defend" }, st);
  assert.equal(st.fails, 0);
  s = r.decide(at({ iron_chestplate: 1 }), st);
  assert.equal(s.verb, "go_to", "nothing left to ask for: off to mine");
  assert.equal(s.site, 0);
  assert.equal(st.fails, 0);
  // From its table, out of the bed's reach: the work it began goes on there.
  const far = state({ armor_on: true });
  s = r.decide(at({ iron_ingot: 7 }, { worn: { Chest: "iron_chestplate" }, pos: { x: 110.5, y: 64, z: 200.5 } }), far);
  assert.deepEqual([s.verb, s.args.x], ["go_to", 102.5]);
});

test("a pickaxe's table the game didn't place is tried again a step aside, a few a day", () => {
  // Its armor seen to: the pickaxe's own table.
  const st = state({ armor_done: true });
  let pos = { x: 101.5, y: 64, z: 201.5 };
  const kit = () => obs({ inv: { stick: 2, crafting_table: 1, oak_planks: 4 }, home: { bed: HOME.bed }, pos });
  let s = r.decide(kit(), st);
  assert.deepEqual([s.verb, s.args, s.wood], ["place", { block: "crafting_table", at: "ahead" }, true]);
  assert.equal(r.TABLE_ASIDES, 2);
  for (let i = 1; i <= r.TABLE_ASIDES; i++) {
    r.learn(s, { status: "failed", why: "the game didn't place it" }, st);
    assert.equal(st.fails, 0);
    const aside = r.decide(kit(), st);
    assert.equal(aside.verb, "go_to");
    // Round the bed, within home, so the next step is the place from there, no walk back.
    assert.equal(Math.hypot(aside.args.x - 100.5, aside.args.z - 200.5), r.TABLE_ASIDE);
    r.learn(aside, { status: "done", outcome: "arrived" }, st);
    pos = { x: aside.args.x, y: 64, z: aside.args.z };
    s = r.decide(kit(), st);
    assert.equal(s.verb, "place");
  }
  // Past those, a fault as before.
  r.learn(s, { status: "failed", why: "the game didn't place it" }, st);
  assert.equal(st.fails, 1);
});

test("a station it lacks is placed or made, and a failed step leaves armor till tomorrow", () => {
  const st = state();
  let s = r.decide(obs({ inv: { stone_pickaxe: 1, crafting_table: 1 } }), st);
  assert.deepEqual([s.verb, s.args], ["place", { block: "crafting_table", at: "ahead" }]);
  r.learn(s, { status: "done", placed: "crafting_table" }, st);
  // Placed and still not counted as the home's: not made and placed again.
  assert.equal(r.decide(obs({ inv: { stone_pickaxe: 1, crafting_table: 1 } }), st).verb, "go_to");
  assert.equal(st.armor_done, true);
  // From further off, a station is placed only once back beside the bed.
  const far = state({ armor_on: true });
  s = r.decide(obs({ inv: { stone_pickaxe: 1, crafting_table: 1 }, pos: { x: 106.5, y: 64, z: 200.5 } }), far);
  assert.deepEqual([s.verb, s.args], ["go_to", { x: 100.5, y: 64, z: 200.5 }]);
  const home = { ...HOME, table: [101, 64, 201] };
  r.learn(r.step("sleep"), { status: "done" }, st);
  s = r.decide(obs({ home, inv: { stone_pickaxe: 1, cobblestone: 5 } }), st);
  assert.deepEqual([s.verb, s.args], ["withdraw", { item: "iron_ingot", count: 24 }]);
  r.learn(s, { status: "failed" }, st);
  s = r.decide(obs({ home, inv: { stone_pickaxe: 1, cobblestone: 5 } }), st);
  assert.deepEqual([s.verb, s.args], ["withdraw", { item: "cobblestone", count: 3 }]);
  r.learn(s, { status: "done" }, st);
  s = r.decide(obs({ home, inv: { stone_pickaxe: 1, cobblestone: 9 } }), st);
  assert.deepEqual([s.verb, s.args], ["craft", { item: "furnace", count: 1 }]);
  s = r.decide(obs({ home, inv: { stone_pickaxe: 1, furnace: 1 } }), st);
  assert.deepEqual([s.verb, s.args], ["place", { block: "furnace", at: "ahead" }]);
  r.learn(s, { status: "failed", why: "the game refused the placement" }, st);
  assert.equal(st.fails, 0);
  assert.equal(r.decide(obs({ home, inv: { stone_pickaxe: 1, furnace: 1 } }), st).verb, "go_to");
  // A night's sleep starts the next morning's try.
  r.learn(r.step("sleep"), { status: "done" }, st);
  assert.deepEqual(r.decide(obs({ home, inv: { stone_pickaxe: 1, furnace: 1 } }), st).args, { item: "iron_ingot", count: 24 });
  // Nothing toward it: no armor work, and none by night or with iron on.
  assert.equal(r.decide(obs(), state()).verb, "go_to");
  const odd = { Head: "carved_pumpkin", Chest: "elytra", Legs: "iron_leggings", Feet: "diamond_boots" };
  assert.equal(r.decide(obs({ worn: odd, inv: { stone_pickaxe: 1, crafting_table: 1 } }), state()).verb, "go_to");
  const full = { Head: "iron_helmet", Chest: "diamond_chestplate", Legs: "iron_leggings", Feet: "iron_boots" };
  assert.equal(r.decide(obs({ worn: full, inv: { stone_pickaxe: 1, crafting_table: 1 } }), state()).verb, "go_to");
  assert.notEqual(r.decide(obs({ time: NIGHT, inv: { stone_pickaxe: 1, crafting_table: 1 } }), state()).verb, "place");
});

test("a home is walled in before the armor, its gate shut by night and opened by day", () => {
  const st = state({ wall_refused: "" });
  let s = r.decide(obs(), st);
  assert.deepEqual([s.verb, s.args, s.wall], ["home_wall", {}, true]);
  r.learn(s, { status: "failed", why: "needs 46 cobblestone or other plain blocks (has 0)", need: 46, have: 0 }, st);
  assert.equal(st.fails, 0);
  s = r.decide(obs({ inv: { stone_pickaxe: 1, dirt: 6 } }), st);
  assert.deepEqual([s.verb, s.args], ["withdraw", { item: "cobblestone", count: 40 }]);
  r.learn(s, { status: "done", count: 40 }, st);
  s = r.decide(obs({ inv: { stone_pickaxe: 1, dirt: 6, cobblestone: 40 } }), st);
  assert.equal(s.verb, "home_wall");
  r.learn(s, { status: "done", walled: true, blocks: 46, of: 46 }, st);
  // The pack's word on the wall from here: off to mine, and home at dusk to put away.
  const walled = { ...HOME, wall: "open" };
  assert.equal(r.decide(obs({ home: walled }), st).verb, "go_to");
  st.stored_tonight = true;
  s = r.decide(obs({ home: walled, time: NIGHT }), st);
  assert.deepEqual([s.verb, s.args], ["home_wall", { gate: "close" }]);
  r.learn(s, { status: "done", gate: "close" }, st);
  const shut = { ...HOME, wall: "shut" };
  assert.equal(r.decide(obs({ home: shut, time: NIGHT }), st).verb, "sleep");
  r.learn(r.step("sleep"), { status: "done" }, st);
  s = r.decide(obs({ home: shut }), st);
  assert.deepEqual([s.verb, s.args], ["home_wall", { gate: "open" }]);
  // A gate that won't open is a fault: the bot is shut in.
  r.learn(s, { status: "failed", why: "a gate block wouldn't break" }, st);
  assert.equal(st.fails, 1);
  r.learn(s, { status: "done", gate: "open" }, st);
  // Each morning the standing wall is looked over once, then the day goes on.
  s = r.decide(obs({ home: walled }), st);
  assert.deepEqual([s.verb, s.args], ["home_wall", {}]);
  r.learn(s, { status: "failed", why: "nothing to build: the wall stands", walled: true }, st);
  assert.equal(r.decide(obs({ home: walled }), st).verb, "go_to");
});

test("a run begun with the gate shut opens it first, and one whose time is up leaves it open", () => {
  const st = r.freshState();
  assert.deepEqual(r.decide(obs({ home: { ...HOME, wall: "shut" } }), st).args, { gate: "open" });
  const ending = state({ stored_tonight: true });
  assert.equal(r.decide(obs({ home: { ...HOME, wall: "open" }, time: NIGHT }), ending, true).verb, "stop");
});

test("a wall the ground refuses is never tried again for that bed, and one short of blocks waits a day", () => {
  const st = state({ wall_refused: "" });
  let s = r.decide(obs(), st);
  r.learn(s, { status: "refused", why: "the protected points weren't sent for this wall" }, st);
  assert.equal(st.wall_refused, "");
  assert.equal(r.decide(obs(), st).verb, "go_to");
  const st2 = state({ wall_refused: "" });
  s = r.decide(obs(), st2);
  r.learn(s, { status: "refused", why: "the ground drops away", lasting: true }, st2);
  assert.equal(st2.wall_refused, "100,64,200");
  r.learn(r.step("sleep"), { status: "done" }, st2);
  assert.equal(r.decide(obs(), st2).verb, "go_to");
  const short = state({ wall_refused: "", wall_need: 46, wall_asked: 2 });
  assert.equal(r.decide(obs(), short).verb, "go_to");
  assert.equal(short.wall_tried, true);
  // A close that fails leaves the night to the bed as before.
  const night = state({ wall_refused: "", stored_tonight: true });
  r.learn(r.step("home_wall", { gate: "close" }, { wall: true }), { status: "failed", why: "couldn't get to where it builds from" }, night);
  assert.equal(r.decide(obs({ home: { ...HOME, wall: "open" }, time: NIGHT }), night).verb, "sleep");
});

test("shut out of its wall after dark, it goes to the gate and opens it from outside", () => {
  const st = state();
  const shut = { ...HOME, wall: "shut" };
  const night = { tick: 18000 };
  const far = r.decide(obs({ home: shut, time: night, pos: { x: 100.5, y: 64, z: 185.5 } }), st);
  assert.deepEqual([far.verb, far.args.x, far.args.z], ["go_to", 100.5, 200.5]);
  // Close by but beside the ring: still a walk, which goes round to the gate.
  const beside = obs({ home: shut, time: night, pos: { x: 105.5, y: 64, z: 200.5 } });
  const walk = r.decide(beside, st);
  assert.equal(walk.verb, "go_to");
  r.learn(walk, { status: "done", outcome: "at its gate, shut" }, st);
  const atGate = obs({ home: shut, time: night, pos: { x: 100.5, y: 64, z: 205 } });
  assert.deepEqual([r.decide(atGate, st).verb, r.decide(atGate, st).args], ["home_wall", { gate: "open" }]);
  // Inside and shut at night, it stays in.
  assert.notEqual(r.decide(obs({ home: shut, time: night, pos: { x: 100.5, y: 64, z: 200.5 } }), st).args?.gate, "open");
});

test("hurt by day it walks home and rests there until healed, then goes on", () => {
  const st = state();
  const away = { x: 130.5, y: 64, z: 230.5 };
  let s = r.decide(obs({ pos: away, health: 7, hunger: 20 }), st);
  assert.deepEqual([s.verb, s.args, s.why, s.rest], ["go_to", { x: 100.5, y: 64, z: 200.5 }, "hurt: home to rest", true]);
  s = r.decide(obs({ health: 7, hunger: 20 }), st);
  assert.deepEqual([s.verb, s.why], ["wait", "resting at home (health 7)"]);
  assert.equal(st.rest_from, DAY.tick);
  // Over REST_BELOW but short of REST_UNTIL, a rest under way goes on.
  assert.equal(r.decide(obs({ health: 14, hunger: 20, time: { tick: 1400 } }), st).verb, "wait");
  s = r.decide(obs({ health: r.REST_UNTIL, hunger: 20, time: { tick: 1600 } }), st);
  assert.equal(s.verb, "go_to");
  assert.equal(st.rest_from, null);
  // Not hurt enough to start one.
  assert.equal(r.decide(obs({ health: r.REST_BELOW, hunger: 20 }), state()).verb, "go_to");
  assert.equal(r.decide(obs({ health: r.REST_BELOW, hunger: 20 }), state()).why, "");
});

test("shot at and hurt, it holes up where it got away to and heals there, never walking home into the arrows", () => {
  const st = state();
  const away = { x: 108.5, y: 64, z: 204.5 };
  const NOON = { tick: 5000 };
  const hurt = (kw = {}) => obs({ pos: away, health: 6, hunger: 20, shot_at: 500, time: NOON, ...kw });
  let s = r.decide(hurt(), st);
  assert.deepEqual([s.verb, s.args, s.shot], ["hole_up", {}, true]);
  // Down it: sent again as the same rest, and never a night's.
  r.learn(s, { status: "failed", why: "interrupted: hungry, eating", hole: true }, st);
  assert.deepEqual([st.in_hole, st.shot_hole, st.shot_holes, st.fails], [true, true, 0, 0]);
  s = r.decide(hurt(), st);
  assert.deepEqual([s.verb, s.shot], ["hole_up", true]);
  st.torch_done = true;
  r.learn(s, { status: "done", outcome: "rested", hole: false }, st);
  assert.deepEqual([st.in_hole, st.shot_hole, st.shot, st.shot_holes, st.torch_done, st.fails], [false, false, false, 1, true, 0]);
  // The same retreat is never read twice: the rest goes on at home.
  assert.equal(r.decide(hurt(), st).why, "hurt: home to rest");
  // A new one asks for another hole, up to SHOT_HOLES before it is healed again.
  s = r.decide(hurt({ shot_at: 900 }), st);
  assert.equal(s.verb, "hole_up");
  r.learn(s, { status: "refused", why: "a cave is under the spot", hole: false }, st);
  assert.deepEqual([st.shot, st.shot_holes, st.fails], [false, 2, 0]);
  r.learn(r.decide(hurt({ shot_at: 950 }), st), { status: "refused", why: "a cave", hole: false }, st);
  assert.notEqual(r.decide(hurt({ shot_at: 990 }), st).verb, "hole_up");
  // Healed, the count starts over; and a shot that left it well is no hole.
  assert.notEqual(r.decide(hurt({ health: r.REST_BELOW }), st).verb, "hole_up");
  assert.equal(st.shot_holes, 0);
  assert.notEqual(r.decide(hurt({ health: 15, shot_at: 1200 }), state()).verb, "hole_up");
  // A respawn forgets it, and a run winding down goes home.
  const dead = state({ shot: true, shot_hole: true, shot_holes: 2, shot_dark: true });
  r.learn(r.step("respawn"), { status: "done" }, dead);
  assert.deepEqual([dead.shot, dead.shot_hole, dead.shot_holes, dead.shot_dark], [false, false, 0, false]);
  assert.notEqual(r.decide(hurt(), state(), true).verb, "hole_up");
  // A shot by dusk or dark is the night's hole, where it stands; never a day's rest, and
  // never dug for at sunup.
  assert.equal(r.decide(hurt({ time: DUSK }), state()).why, "shot at by night: dug in, out of its range");
  const dark = state();
  const h = r.decide(hurt({ time: NIGHT }), dark);
  assert.deepEqual([h.verb, h.shot], ["hole_up", undefined]);
  assert.notEqual(r.decide(hurt(), dark).verb, "hole_up");
  // At home by dusk or dark, it holes up there rather than wait in its range; forgotten by
  // day, and by the hole.
  const night = state();
  const home = (kw = {}) => obs({ health: 20, hunger: 20, shot_at: 700, time: DUSK, ...kw });
  s = r.decide(home(), night);
  assert.deepEqual([s.verb, s.why], ["hole_up", "shot at by night: dug in, out of its range"]);
  r.learn(s, { status: "done", outcome: "out", hole: false }, night);
  assert.notEqual(r.decide(home({ shot_at: 700 }), night).verb, "hole_up");
  const sunup = state();
  r.decide(home({ time: NIGHT, shot_at: 800 }), sunup);
  assert.equal(sunup.shot_dark, true);
  r.decide(home({ time: NOON, shot_at: 800 }), sunup);
  assert.equal(sunup.shot_dark, false);
  // One that ran into the night came out at sunup: a night done, its resets with it.
  const long = state({ torch_done: true, stored_tonight: true });
  r.learn(r.step("hole_up", {}, { shot: true }), { status: "done", outcome: "out", hole: false }, long);
  assert.deepEqual([long.torch_done, long.stored_tonight, long.shot_holes], [false, false, 1]);
  // One cut short is a cut as any: a pause, and the reflex's count.
  const cut = state();
  r.learn(r.step("hole_up", {}, { shot: true }), { status: "failed", why: "interrupted: a zombie hurt the bot, fighting back", hole: true }, cut);
  assert.deepEqual([cut.shot_hole, cut.fails], [true, 0]);
});

test("a walk that failed well on its way is sent again with no fault, a few times", () => {
  const st = state();
  const walk = { ...r.step("go_to", { x: 100.5, y: 100, z: 200.5 }), from: { x: 110, y: 70, z: 200 } };
  r.learn(walk, { status: "failed", outcome: "stuck", at: { x: 104, y: 84, z: 200 } }, st);
  assert.deepEqual([st.fails, st.crawls], [0, 1]);
  // No nearer, or no start known: a fault as before.
  r.learn(walk, { status: "failed", outcome: "stuck", at: { x: 110, y: 70, z: 200 } }, st);
  assert.equal(st.fails, 1);
  r.learn(r.step("go_to", { x: 100.5, y: 100, z: 200.5 }), { status: "failed", outcome: "stuck", at: { x: 100, y: 99, z: 200 } }, st);
  assert.equal(st.fails, 2);
  // Past CRAWLS_MAX running, they count; a walk done starts them over.
  const many = state({ crawls: r.CRAWLS_MAX });
  r.learn(walk, { status: "failed", outcome: "stuck", at: { x: 104, y: 84, z: 200 } }, many);
  assert.equal(many.fails, 1);
  r.learn(walk, { status: "done", outcome: "arrived", at: { x: 100.5, y: 100, z: 200.5 } }, many);
  assert.equal(many.crawls, 0);
  // An interrupted walk goes by its own count, and a tagged one keeps its own handling.
  const cut = state();
  r.learn(walk, { status: "failed", outcome: "interrupted: a creeper, fleeing", at: { x: 104, y: 84, z: 200 } }, cut);
  assert.deepEqual([cut.crawls ?? 0, cut.interrupts], [0, 1]);
  const legs = state();
  const leg = { ...r.step("go_to", { x: 100.5, y: 100, z: 200.5 }, { roam: true }), from: { x: 110, y: 70, z: 200 } };
  r.learn(leg, { status: "failed", outcome: "stuck", at: { x: 104, y: 84, z: 200 } }, legs);
  const plain = state();
  r.learn(leg, { status: "failed", outcome: "stuck", at: { x: 110, y: 70, z: 200 } }, plain);
  assert.equal(legs.fails, 0);
  assert.deepEqual([legs.sheep_heading, plain.sheep_heading], [1, 1]);
});

test("a rest eats first when it is too hungry to heal, and none without food", () => {
  const st = state();
  const fed = obs({ health: 5, hunger: 12, inv: { stone_pickaxe: 1, bread: 3 } });
  let s = r.decide(fed, st);
  assert.deepEqual([s.verb, s.why, s.rest], ["eat", "hurt: eating to heal", true]);
  r.learn(s, { status: "done" }, st);
  assert.equal(st.rest_done, false);
  // A meal that won't go down gives up today's rest, and isn't a fault.
  r.learn(s, { status: "failed", why: "no food" }, st);
  assert.deepEqual([st.rest_done, st.fails], [true, 0]);
  assert.equal(r.decide(fed, st).why, "");
  // A reflex had the body: tried again after the wait.
  const busy = state();
  r.learn(s, { status: "failed", why: "busy with flee" }, busy);
  assert.deepEqual([busy.rest_done, busy.pause], [false, true]);
  // Starving with nothing to eat: a wait heals nothing, so it goes on.
  assert.notEqual(r.decide(obs({ health: 5, hunger: 12 }), state()).why, "resting at home (health 5)");
});

test("a rest that doesn't heal is given up for the day, and tried again after sleep", () => {
  const st = state();
  assert.equal(r.decide(obs({ health: 6, hunger: 20 }), st).verb, "wait");
  assert.equal(r.decide(obs({ health: 6, hunger: 20, time: { tick: DAY.tick + r.REST_MAX_TICKS + 1 } }), st).why, "");
  assert.equal(st.rest_done, true);
  assert.notEqual(r.decide(obs({ health: 6, hunger: 20 }), st).verb, "wait");
  r.learn(r.step("sleep"), { status: "done" }, st);
  assert.equal(st.rest_done, false);
  // Unreadable health never rests.
  assert.notEqual(r.decide(obs({ health: null, hunger: 20 }), state()).verb, "wait");
});

test("the routine's foods are the pack's", async () => {
  const R = await import("../jbrain-bot/scripts/bot_rules.js");
  assert.deepEqual([...r.FOOD_IDS].sort(), Object.keys(R.FOOD).sort());
});

test("the torch ring is the pack's, and lit once the inner corners are", async () => {
  const R = await import("../jbrain-bot/scripts/bot_rules.js");
  assert.equal(r.TORCH_RING, R.TORCH_RING);
  const st = state();
  const inner = { bed: [100, 64, 200], chests: 1, torches: 2, lit: [[102, 202], [98, 198]] };
  let s = r.decide(obs({ home: inner, inv: { stone_pickaxe: 1, torch: 4 } }), st);
  assert.deepEqual([s.verb, s.args, s.torch], ["go_to", { x: 108.5, y: 64, z: 200.5 }, true]);
  s = r.decide(obs({ home: inner, inv: { stone_pickaxe: 1, torch: 4 }, pos: { x: 106.5, y: 64, z: 200.5 } }), st);
  assert.deepEqual([s.verb, s.args.at], ["place", { x: 108, y: 64, z: 200 }]);
  // Two steps up or down on the ring, as its ground falls away from the bed.
  for (const y of [64, 65, 63, 66]) r.learn(r.step("place", {}, { torch: true, corner: `108,${y},200` }), { status: "failed", why: "nothing solid under that spot" }, st);
  s = r.decide(obs({ home: inner, inv: { stone_pickaxe: 1, torch: 4 }, pos: { x: 106.5, y: 64, z: 200.5 } }), st);
  assert.deepEqual(s.args.at, { x: 108, y: 62, z: 200 });
  // One inner corner lit and the rest refusing every height: the ring all the same.
  const one = { ...inner, torches: 1, lit: [[102, 202]] };
  const st2 = state();
  for (const [x, z] of [[98, 198], [102, 198], [98, 202]]) {
    for (const y of [64, 65, 63]) st2.torch_tried.push(`${x},${y},${z}`);
  }
  assert.deepEqual(r.decide(obs({ home: one, inv: { stone_pickaxe: 1, torch: 4 } }), st2).args, { x: 108.5, y: 64, z: 200.5 });
});

test("a rest is timed across dawn, and one dusk cut short leaves the next day's whole", () => {
  // Out of a hole at MORNING, hurt: the wrap to tick 0 is no time at all.
  const st = state();
  assert.equal(r.decide(obs({ health: 6, hunger: 20, time: { tick: 23600 } }), st).verb, "wait");
  assert.equal(r.decide(obs({ health: 7, hunger: 20, time: { tick: 100 } }), st).verb, "wait");
  assert.equal(st.rest_done, false);
  // Begun just before dusk: the night drops it, and the morning's rest starts afresh.
  const late = state();
  assert.equal(r.decide(obs({ health: 6, hunger: 20, time: { tick: 10500 } }), late).verb, "wait");
  r.decide(obs({ health: 6, hunger: 20, time: DUSK }), late);
  assert.equal(late.rest_from, null);
  r.learn(r.step("sleep"), { status: "done" }, late);
  assert.equal(r.decide(obs({ health: 6, hunger: 20, time: { tick: 500 } }), late).verb, "wait");
  assert.equal(late.rest_done, false);
});

test("a rest meal a reflex cut short is an interruption, not a rest given up", () => {
  const st = state();
  r.learn(r.step("eat", {}, { rest: true }), { status: "failed", outcome: "interrupted: a zombie hurt the bot, fighting back" }, st);
  assert.deepEqual([st.rest_done, st.pause, st.interrupts], [false, true, 1]);
});

const DARK = { bed: [100, 64, 200], chests: 1, chest: [101, 64, 201] };

test("a dark home is lit at two inner corners: coal and sticks from the chest, torches, placed", () => {
  const st = state();
  const at = (inv, kw = {}) => r.decide(obs({ home: DARK, inv: { stone_pickaxe: 1, ...inv }, ...kw }), st);
  // A morning's pack: kit only, as a night's putting away leaves it.
  let s = at({});
  assert.deepEqual([s.verb, s.args, s.torch], ["withdraw", { item: "coal", count: 2 }, true]);
  r.learn(s, { status: "done" }, st);
  s = at({ coal: 2 });
  assert.deepEqual([s.verb, s.args], ["withdraw", { item: "stick", count: 4 }]);
  r.learn(s, { status: "done" }, st);
  assert.deepEqual(st.torch_asked, ["coal", "stick"]);
  // Planks do for sticks, and a log for planks.
  assert.deepEqual(at({ coal: 2, oak_planks: 2 }).args, { item: "stick", count: 4 });
  assert.deepEqual(at({ coal: 2, birch_log: 1 }).args, { item: "birch_planks", count: 4 });
  s = at({ coal: 2, stick: 4 });
  assert.deepEqual([s.verb, s.args], ["craft", { item: "torch", count: 4 }]);
  // The nearest corner from where it stands, 2 in from the wall's ring.
  s = at({ torch: 4 });
  assert.deepEqual([s.verb, s.args, s.corner], ["place", { block: "torch", at: { x: 102, y: 64, z: 202 } }, "102,64,202"]);
  r.learn(s, { status: "done", placed: "torch" }, st);
  assert.deepEqual(st.torch_lit, ["102,202"]);
  // The next is out of reach: a walk to it, then the place there, whatever the sort says.
  const lit1 = { home: { ...DARK, torches: 1 } };
  s = at({ torch: 3 }, lit1);
  assert.deepEqual([s.verb, s.args], ["go_to", { x: 102.5, y: 64, z: 198.5 }]);
  r.learn(s, { status: "done", outcome: "arrived" }, st);
  s = at({ torch: 3 }, { ...lit1, pos: { x: 100.5, y: 64, z: 200.5 } });
  assert.deepEqual([s.verb, s.args.at], ["place", { x: 102, y: 64, z: 198 }]);
  // Ground a step up there: the next height in the same corner.
  r.learn(s, { status: "failed", why: "that spot isn't empty" }, st);
  assert.deepEqual(at({ torch: 3 }, { ...lit1, pos: { x: 100.5, y: 64, z: 200.5 } }).args.at, { x: 102, y: 65, z: 198 });
  // Lit: on to the day.
  assert.notEqual(r.decide(obs({ home: { ...DARK, torches: 2 } }), st).torch, true);
  assert.equal(st.torch_on, false);
});

test("torches wait for what they lack, give up on a failure till tomorrow, and are no fault", () => {
  // No coal, and the chest already asked: nothing for now, but coal a mine brings later
  // still lights it today.
  const st = state({ torch_asked: ["coal", "stick"] });
  assert.notEqual(r.decide(obs({ home: DARK }), st).torch, true);
  assert.equal(st.torch_done, false);
  assert.equal(r.decide(obs({ home: DARK, inv: { stone_pickaxe: 1, coal: 3, stick: 2 } }), st).args.item, "torch");
  r.learn(r.step("sleep"), { status: "done" }, st);
  assert.deepEqual([st.torch_done, st.torch_asked, st.torch_tried, st.torch_lit], [false, [], [], []]);
  // A craft or a walk that fails ends today's torches, no fault.
  for (const verb of ["craft", "go_to"]) {
    const f = state({ fails: 1 });
    r.learn(r.step(verb, {}, { torch: true }), { status: "failed", why: "stuck" }, f);
    assert.deepEqual([verb, f.torch_done, f.fails], [verb, true, 1]);
  }
  // Every height of every corner refused: on to the ring, and every height of that refused
  // too, done for today.
  const pl = state();
  for (const x of [98, 102]) for (const z of [198, 202]) for (const y of [63, 64, 65]) {
    r.learn(r.step("place", {}, { torch: true, corner: `${x},${y},${z}` }), { status: "failed", why: "that spot isn't empty" }, pl);
  }
  assert.equal(r.decide(obs({ home: DARK, inv: { stone_pickaxe: 1, torch: 4 } }), pl).torch, true);
  for (const [i, j] of [[1, 0], [0, 1], [-1, 0], [0, -1], [1, 1], [-1, -1], [1, -1], [-1, 1]]) {
    for (const dy of [0, 1, -1, 2, -2]) pl.torch_tried.push(`${100 + 8 * i},${64 + dy},${200 + 8 * j}`);
  }
  assert.notEqual(r.decide(obs({ home: DARK, inv: { stone_pickaxe: 1, torch: 4 } }), pl).torch, true);
  assert.equal(pl.torch_done, true);
  // Never a corner already lit, or the one it stands in.
  const one = r.decide(obs({ home: { ...DARK, torches: 1, lit: [[102, 202]] }, inv: { stone_pickaxe: 1, torch: 4 } }), state());
  assert.notDeepEqual([one.args.at?.x, one.args.at?.z], [102, 202]);
  const on = r.decide(obs({ home: DARK, inv: { stone_pickaxe: 1, torch: 4 }, pos: { x: 102.5, y: 64, z: 202.5 } }), state());
  assert.notDeepEqual(on.args.at, { x: 102, y: 64, z: 202 });
  // A reflex had the body: tried again after the wait.
  const busy = state();
  r.learn(r.step("craft", {}, { torch: true }), { status: "failed", why: "busy with flee" }, busy);
  assert.deepEqual([busy.torch_done, busy.pause], [false, true]);
});

test("with no home and a bed, it walks to the open ground found and puts the bed down", () => {
  const st = state();
  const spot = { x: 120, y: 65, z: 210 };
  const homeless = (kw = {}) => obs({ home: null, inv: { stone_pickaxe: 1, white_bed: 1 }, ...kw });
  let s = r.decide(homeless({ home_spot: spot }), st);
  assert.deepEqual([s.verb, s.args, s.settle], ["go_to", { x: 120.5, y: 65, z: 210.5 }, true]);
  assert.deepEqual(st.settle, spot);
  // Kept: the pack finds it once.
  s = r.decide(homeless({ pos: { x: 118.5, y: 65, z: 210.5 } }), st);
  assert.deepEqual([s.verb, s.args], ["place", { block: "white_bed", at: spot }]);
  r.learn(s, { status: "failed", why: "the game refused the placement" }, st);
  assert.equal(st.halt, "");
  r.learn(s, { status: "failed", why: "the game refused the placement" }, st);
  assert.match(st.halt, /couldn't put its bed down/);
  const ok = state({ settle: spot });
  r.learn(s, { status: "done", placed: "white_bed" }, ok);
  assert.deepEqual([ok.settle, ok.halt], [null, ""]);
  // Standing in the spot: a step off first.
  assert.deepEqual(r.decide(homeless({ pos: { x: 120.5, y: 65, z: 210.5 } }), state({ settle: spot })).args, { x: 124.5, y: 65, z: 210.5 });
  // No open ground in reach (trial 76, a forest): by day legs on to look again, each a
  // new heading, then a stop with why; by night the homeless holes.
  const lost = state();
  // A spiral: walked from each leg's end, no spot twice.
  let at = { x: 101.5, y: 64, z: 201.5 };
  const ends = new Set([`${at.x},${at.z}`]);
  for (let i = 0; i < r.SETTLE_LEGS; i++) {
    const leg = r.decide(homeless({ pos: at }), lost);
    assert.deepEqual([leg.verb, leg.homeless], ["go_to", true]);
    at = { x: leg.args.x, y: 64, z: leg.args.z };
    ends.add(`${at.x},${at.z}`);
  }
  assert.equal(ends.size, r.SETTLE_LEGS + 1);
  // Never in the dark: after the night's holes, the stop.
  assert.notEqual(r.decide(homeless({ time: NIGHT }), state({ homeless_holes: r.HOLE_SPOTS })).verb, "go_to");
  r.learn(r.step("go_to", {}, { homeless: true }), { status: "failed", why: "stuck" }, lost);
  assert.equal(lost.fails, 0);
  assert.match(r.decide(homeless(), lost).why, /no open, level ground/);
  const dark = r.decide(homeless({ time: NIGHT }), state());
  assert.deepEqual([dark.verb, dark.homeless], ["hole_up", true]);
  assert.equal(r.decide(homeless({ time: NIGHT, home_spot: spot }), state()).verb, "go_to");
  assert.equal(r.decide(obs({ home: null }), state()).verb, "shear");
});

test("a home without a chest gets the one in the pack, once a day", () => {
  const st = state();
  const bare = { bed: [100, 64, 200], chests: 0, torches: 2 };
  const s = r.decide(obs({ home: bare, inv: { stone_pickaxe: 1, chest: 1 } }), st);
  assert.deepEqual([s.verb, s.args, s.chest], ["place", { block: "chest", at: "ahead" }, true]);
  r.learn(s, { status: "failed", why: "that spot is the home's gateway" }, st);
  assert.deepEqual([st.chest_tried, st.fails], [true, 0]);
  assert.notEqual(r.decide(obs({ home: bare, inv: { stone_pickaxe: 1, chest: 1 } }), st).chest, true);
  r.learn(r.step("sleep"), { status: "done" }, st);
  assert.equal(st.chest_tried, false);
});

test("night far from home with a straw bed: slept in where it is, not the walk home", () => {
  const st = state();
  const far = { pos: { x: 160.5, y: 64, z: 200.5 }, inv: { stone_pickaxe: 1, straw_bed: 2 } };
  assert.equal(r.decide(obs({ ...far, time: DUSK }), st).verb, "wait");
  let s = r.decide(obs({ ...far, time: NIGHT }), st);
  assert.deepEqual([s.verb, s.args, s.camp], ["place", { block: "straw_bed", at: "ahead" }, true]);
  r.learn(s, { status: "done" }, st);
  s = r.decide(obs({ ...far, time: NIGHT }), st);
  assert.deepEqual([s.verb, s.camp], ["sleep", true]);
  r.learn(s, { status: "done", outcome: "slept" }, st);
  assert.deepEqual([st.camp_placed, st.camp_tried], [false, false]);
  // Close to home, or without one, the night is home as before.
  assert.equal(r.decide(obs({ time: NIGHT, pos: { x: 120.5, y: 64, z: 200.5 }, inv: { straw_bed: 1 } }), state()).verb, "go_to");
  assert.equal(r.decide(obs({ time: NIGHT, pos: far.pos }), state()).verb, "go_to");
});

test("a straw bed refused or a camp night cut short: dug in there, then home the next", () => {
  const st = state();
  const far = { pos: { x: 160.5, y: 64, z: 200.5 }, inv: { stone_pickaxe: 1, straw_bed: 1 }, time: NIGHT };
  let s = r.decide(obs(far), st);
  r.learn(s, { status: "failed", why: "nothing solid under that spot" }, st);
  assert.deepEqual([st.camp_tried, st.fails], [true, 0]);
  assert.equal(r.decide(obs(far), st).verb, "go_to");
  const st2 = state({ camp_placed: true });
  s = r.decide(obs(far), st2);
  r.learn(s, { status: "refused", why: "a hostile mob is within 8 blocks" }, st2);
  st2.pause = false;
  assert.equal(r.decide(obs(far), st2).verb, "hole_up");
  // A death puts it back at the home bed: the straw one is left where it was.
  r.learn(r.step("respawn"), { status: "done" }, st2);
  assert.equal(st2.camp_placed, false);
});

test("a camp is each night's own, a busy sleep sent again, and a straw bed never the home", () => {
  const st = state({ camp_placed: true, camp_tried: true });
  r.decide(obs(), st);
  assert.deepEqual([st.camp_placed, st.camp_tried], [false, false]);
  const far = { pos: { x: 160.5, y: 64, z: 200.5 }, inv: { stone_pickaxe: 1, straw_bed: 1 }, time: NIGHT };
  const st2 = state({ camp_placed: true });
  const s = r.decide(obs(far), st2);
  r.learn(s, { status: "failed", why: "busy with flee" }, st2);
  assert.deepEqual([st2.pause, st2.camp_tried, st2.hole_next], [true, false, false]);
  const spot = { x: 120, y: 65, z: 210 };
  const p = r.decide(obs({ home: null, home_spot: spot, pos: { x: 121.5, y: 65, z: 211.5 }, inv: { straw_bed: 1, red_bed: 1 } }), state({ settle: spot }));
  assert.deepEqual([p.verb, p.args.block], ["place", "red_bed"]);
  assert.equal(r.decide(obs({ home: null, inv: { straw_bed: 1 } }), state()).verb, "shear");
});

test("no home, bare-handed, with trees in sight: a sword first, then the sheep", () => {
  const lost = (inv, kw = {}) => obs({ home: null, inv, blocks: { log: { x: 110, y: 64, z: 200 } }, ...kw });
  let s = r.decide(lost({}), state());
  assert.deepEqual([s.verb, s.args.block], ["collect", "oak_log"]);
  s = r.decide(lost({ birch_log: 4 }), state());
  assert.deepEqual([s.verb, s.args.item], ["craft", "birch_planks"]);
  // Armed, or no tree in sight, or after dark: the sheep as before.
  assert.equal(r.decide(lost({ wooden_sword: 1 }), state()).verb, "shear");
  assert.equal(r.decide(obs({ home: null, inv: {} }), state()).verb, "shear");
  assert.notEqual(r.decide(lost({}, { time: NIGHT }), state()).verb, "collect");
  // Every kind looked for near: no walk out for wood, the sheep instead.
  const looked = state({ wood_tried: [...r.WOODS] });
  assert.equal(r.decide(lost({}), looked).verb, "shear");
  // Asked again and again, the day's walks out for wood are never spent.
  for (let i = 0; i < 20; i++) r.decide(lost({}), looked);
  assert.equal(looked.wood_roams ?? 0, 0);
  // A table left far off is made again where it stands, never walked back to.
  const far = state({ bm_table: [400, 64, 400] });
  assert.deepEqual(r.decide(lost({ oak_planks: 20 }), far).args, { item: "crafting_table", count: 1 });
});

test("no home and no bed: wool from sheep (shears or none), planks, then a bed at a table", () => {
  const st = state();
  const lost = (inv, kw = {}) => obs({ home: null, inv, ...kw });
  // No shears made first: the pack kills the sheep for its wool.
  let s = r.decide(lost({ iron_ingot: 2 }), st);
  assert.deepEqual([s.verb, s.bedmake], ["shear", true]);
  s = r.decide(lost({ shears: 1 }), st);
  assert.equal(s.verb, "shear");
  r.learn(s, { status: "failed", why: "no sheep the bot may shear within 40 blocks" }, st);
  // None in sight is no try spent: the line's legs count those.
  assert.deepEqual([st.shear_tries, st.fails], [0, 0]);
  // A kill that got wool isn't a try spent either; a chase that got none is.
  const got = state();
  r.learn(s, { status: "done", outcome: "killed", count: 1 }, got);
  assert.equal(got.shear_tries, 0);
  r.learn(s, { status: "failed", why: "the sheep got away" }, got);
  assert.equal(got.shear_tries, 1);
  // No sheep in sight at all: a straight line out, leg after leg the same way.
  let roam = r.decide(lost({ shears: 1 }), st);
  assert.deepEqual([roam.verb, roam.args, roam.roam], ["go_to", { x: 101.5 + r.SHEEP_LEG, z: 201.5 }, true]);
  r.learn(roam, { status: "done", outcome: "arrived" }, st);
  assert.equal(r.decide(lost({ shears: 1 }), st).verb, "shear");
  r.learn(s, { status: "failed", why: "no sheep the bot may shear within 40 blocks" }, st);
  roam = r.decide(lost({ shears: 1 }), st);
  assert.deepEqual(roam.args, { x: 101.5 + r.SHEEP_LEG, z: 201.5 });
  // A leg it couldn't walk (an ocean): a quarter round, and no fault.
  r.learn(roam, { status: "failed", outcome: "timeout" }, st);
  assert.equal(st.fails, 0);
  r.learn(s, { status: "failed", why: "no sheep the bot may shear within 40 blocks" }, st);
  assert.deepEqual(r.decide(lost({ shears: 1 }), st).args, { x: 101.5, z: 201.5 + r.SHEEP_LEG });
  // Never a leg at night or as the run winds down.
  const dark = state({ shear_wait: true });
  assert.notEqual(r.decide(lost({ shears: 1 }, { time: NIGHT }), dark, true).verb, "go_to");
  assert.notEqual(r.decide(lost({ shears: 1 }), dark, true).verb, "go_to");
  // Sheep in sight it may not take: each try spent, so the day's look ends.
  const pen = state();
  const penned = { mobs: [{ type: "sheep", d: 5, hostile: false }] };
  const t = r.decide(lost({ shears: 1 }, penned), pen);
  assert.equal(t.seen, true);
  r.learn(t, { status: "failed", why: "no sheep the bot may shear within 40 blocks" }, pen);
  assert.equal(pen.shear_tries, 1);
  // The day's legs walked: the day's look is over.
  const far = state({ shear_wait: true, sheep_legs: r.SHEEP_LEGS });
  assert.notEqual(r.decide(lost({ shears: 1 }), far).verb, "go_to");
  assert.equal(far.shear_tries, 8);
  r.learn(s, { status: "failed", why: "no sheep the bot may shear within 40 blocks" }, st);
  // Shorn sheep in sight: a minute's wait for wool to grow back, then the next try.
  const sheep = { mobs: [{ type: "sheep", d: 3, hostile: false }] };
  assert.equal(r.decide(lost({ shears: 1 }, { ...sheep, time: { tick: 2000 } }), st).verb, "wait");
  assert.equal(r.decide(lost({ shears: 1 }, { ...sheep, time: { tick: 2000 + r.SHEAR_WAIT - 1 } }), st).verb, "wait");
  assert.equal(r.decide(lost({ shears: 1 }, { ...sheep, time: { tick: 2000 + r.SHEAR_WAIT } }), st).verb, "shear");
  // Wooly ones it gave up on in sight: a leg on from them, never a wait for wool.
  const gave = state();
  const seen = r.decide(lost({ shears: 1 }, sheep), gave);
  r.learn(seen, { status: "failed", why: "no sheep the bot may shear within 40 blocks: the ones near can't be reached" }, gave);
  roam = r.decide(lost({ shears: 1 }, sheep), gave);
  assert.deepEqual([roam.verb, roam.roam, gave.shear_far], ["go_to", true, false]);
  // Lambs alone in sight: a leg on as well.
  const lambs = state();
  r.learn(r.decide(lost({ shears: 1 }, sheep), lambs), { status: "failed", why: "no sheep the bot may shear within 40 blocks: none near will grow wool soon" }, lambs);
  assert.deepEqual([r.decide(lost({ shears: 1 }, sheep), lambs).verb, lambs.shear_far], ["go_to", false]);
  st.shear_tries = 8;
  assert.equal(r.decide(lost({ shears: 1 }), st).verb, "collect");
  assert.match(r.decide(lost({ shears: 1, oak_log: 2, wooden_sword: 1, wooden_pickaxe: 1 }), st).why, /looks again tomorrow/);
  st.sheep_days = 2;
  assert.match(r.decide(lost({ shears: 1 }), st).why, /give it a bed.*no wool after 8 shears: no sheep/);
  s = r.decide(lost({ white_wool: 2, black_wool: 1, oak_log: 1 }), st);
  assert.deepEqual(s.args, { item: "oak_planks", count: 4 });
  s = r.decide(lost({ white_wool: 3 }), st);
  assert.deepEqual([s.verb, s.args, s.wood], ["collect", { block: "oak_log", count: 2 }, true]);
  r.learn(s, { status: "failed", why: "no oak_log in reach" }, st);
  assert.equal(r.decide(lost({ white_wool: 3 }), st).args.block, "spruce_log");
  // No table near: more planks, one made, and set down.
  assert.deepEqual(r.decide(lost({ white_wool: 3, oak_planks: 4 }), st).args.block, "spruce_log");
  assert.deepEqual(r.decide(lost({ white_wool: 3, oak_planks: 7 }), st).args, { item: "crafting_table", count: 1 });
  const put = r.decide(lost({ white_wool: 3, oak_planks: 3, crafting_table: 1 }), st);
  assert.deepEqual([put.verb, put.args, put.station], ["place", { block: "crafting_table", at: "ahead" }, true]);
  const placed = state();
  r.learn(put, { status: "done", at: { x: 102, y: 64, z: 201 } }, placed);
  assert.deepEqual(r.decide(lost({ white_wool: 3, oak_planks: 3 }), placed).args, { item: "bed", count: 1 });
  const refused = state();
  r.learn(put, { status: "failed", why: "nothing solid under that spot" }, refused);
  assert.match(r.decide(lost({ white_wool: 3, oak_planks: 3, crafting_table: 1 }), refused).why, /give it a bed/);
  const table = { blocks: { crafting_table: [110, 64, 200] } };
  s = r.decide(lost({ white_wool: 3, oak_planks: 4 }, table), st);
  assert.deepEqual([s.verb, s.args], ["go_to", { x: 110.5, y: 64, z: 200.5 }]);
  s = r.decide(lost({ white_wool: 3, oak_planks: 4 }, { ...table, pos: { x: 109.5, y: 64, z: 200.5 } }), st);
  assert.deepEqual([s.verb, s.args], ["craft", { item: "bed", count: 1 }]);
  assert.match(r.decide(lost({}), st).why, /give it a bed.*no wool after 8/);
});

test("no home and no bed from dusk: dug in till sunup, a few spots tried", () => {
  const st = state();
  const dark = obs({ home: null, inv: { raw_iron: 3 }, time: NIGHT });
  let s = r.decide(dark, st);
  assert.deepEqual([s.verb, s.homeless], ["hole_up", true]);
  // From dusk, before the night's mobs are about (trial 52 waited for dark and died three times).
  assert.equal(r.decide(obs({ home: null, inv: {}, time: { tick: 12000 } }), state()).verb, "hole_up");
  // Refused (trial 33: a ravine): 8 on, and another try there.
  r.learn(s, { status: "refused", why: "no side to dig a way out of a hole to" }, st);
  s = r.decide(dark, st);
  assert.deepEqual([s.verb, s.args], ["go_to", { x: 109.5, z: 201.5 }]);
  r.learn(s, { status: "done" }, st);
  s = r.decide(dark, st);
  assert.equal(s.verb, "hole_up");
  for (let i = 1; i < r.HOLE_SPOTS; i++) {
    r.learn(r.step("hole_up", {}, { homeless: true }), { status: "failed", why: "no room" }, st);
    if (i < r.HOLE_SPOTS - 1) assert.equal(r.decide(dark, st).verb, "go_to");
  }
  // Never a fault: the run isn't stopped short of its last spot.
  assert.equal(st.fails, 0);
  // All tried: on with the night's work, no hole again till the next dusk.
  assert.notEqual(r.decide(dark, st).verb, "hole_up");
  // A bed in the pack: put down at once, night or not.
  assert.notEqual(r.decide(obs({ home: null, inv: { red_bed: 1 }, time: NIGHT, home_spot: { x: 120, y: 65, z: 210 } }), state()).verb, "hole_up");
  // The next day clears it.
  r.decide(obs({ home: null, inv: {} }), st);
  assert.equal(r.decide(dark, st).verb, "hole_up");
});

test("no sheep found in a day's tries: it looks again the next days, then stops", () => {
  const st = state({ shear_tries: 8, wood_roams: r.WOOD_ROAMS });
  // Its spare hours on wood for the bed and its table first, each kind looked for once.
  const bare = r.decide(obs({ home: null, inv: {} }), st);
  assert.deepEqual([bare.verb, bare.args, bare.wood], ["collect", { block: "oak_log", count: 2 }, true]);
  st.wood_tried = [...r.WOODS];
  const lost = (time = DAY) => obs({ home: null, inv: {}, time });
  assert.match(r.decide(lost(), st).why, /looks again tomorrow/);
  assert.match(r.decide(obs({ home: null, inv: { oak_log: 2, stone_sword: 1, stone_pickaxe: 1 } }), state({ shear_tries: 8 })).why, /looks again tomorrow/);
  for (let day = 1; day < r.SHEEP_DAYS; day++) {
    assert.equal(r.decide(lost(NIGHT), st).verb, "hole_up");
    // A new day: its tries back.
    assert.equal(r.decide(lost(), st).verb, "shear");
    st.shear_tries = 8;
  }
  assert.match(r.decide(lost(), st).why, /give it a bed.*no wool after 8/);
  // Winding down: the stop, never a wait. A night with no hole to be had is waited out
  // where it is (trial 58), and tried again from the spawn after a death.
  assert.equal(r.decide(lost(), state({ shear_tries: 8 }), true).verb, "stop");
  const holeless = state({ shear_tries: 8, homeless_holes: r.HOLE_SPOTS, sheep_night: true });
  assert.deepEqual([r.decide(lost(NIGHT), holeless).verb, r.decide(lost(NIGHT), holeless).why], ["wait", "no hole dug tonight: waiting out the night where it is"]);
  // Sheep in sight after dark: still the wait, not a chase.
  assert.equal(r.decide(obs({ home: null, inv: {}, time: NIGHT, mobs: [{ type: "sheep" }] }), holeless).verb, "wait");
  // Wool and planks, its table a few blocks off: walked to that night for the bed.
  const table = [107, 64, 201];
  const bedNight = r.decide(obs({ home: null, inv: { white_wool: 3, oak_planks: 3 }, time: NIGHT, blocks: { crafting_table: table } }), holeless);
  assert.deepEqual([bedNight.verb, bedNight.args.x], ["go_to", 107.5]);
  r.learn(r.step("respawn"), { status: "done" }, holeless);
  assert.equal(r.decide(lost(NIGHT), holeless).verb, "hole_up");
  // Its last day: a night with none stops.
  assert.equal(r.decide(lost(NIGHT), state({ shear_tries: 8, homeless_holes: r.HOLE_SPOTS, sheep_night: true, sheep_days: r.SHEEP_DAYS - 1 })).verb, "stop");
});

test("under its bed in a mine's tunnel is not home: it walks up, not sleeps there", () => {
  const st = state();
  const under = r.decide(obs({ pos: { x: 100.5, y: 52, z: 200.3 }, time: NIGHT }), st);
  assert.equal(under.verb, "go_to");
  assert.equal(under.args.y, 64);
  assert.equal(r.decide(obs({ pos: { x: 100.5, y: 64, z: 201.5 }, time: NIGHT }), state({ stored_tonight: true })).verb, "sleep");
});

test("no trees near: it walks a straight line out to look again, turning where it's shut", () => {
  const st = state({ shear_tries: 8, wood_tried: [...r.WOODS] });
  const lost = () => r.decide(obs({ home: null, inv: {} }), st);
  const ways = [];
  for (let leg = 0; leg < r.WOOD_ROAMS; leg++) {
    const walk = lost();
    assert.deepEqual([walk.verb, walk.wood_roam], ["go_to", true]);
    assert.equal(Math.hypot(walk.args.x - 101.5, walk.args.z - 201.5), r.WOOD_ROAM);
    ways.push([Math.sign(walk.args.x - 101.5), Math.sign(walk.args.z - 201.5)]);
    // Walked (the first two) goes on the same way; short of it is still somewhere new, no
    // fault, and turns a quarter round. Every kind is looked for again either way.
    r.learn(walk, leg < 2 ? { status: "done", outcome: "arrived" } : { status: "failed", why: "no path there" }, st);
    assert.equal(st.fails, 0);
    assert.deepEqual(st.wood_tried, []);
    const look = lost();
    assert.deepEqual(look.args, { block: "oak_log", count: 2 });
    r.learn(look, { status: "failed", why: "no more oak_log in reach within 32 blocks" }, st);
    st.wood_tried = [...r.WOODS];
  }
  assert.deepEqual(ways.slice(0, 5), [[-1, 0], [-1, 0], [-1, 0], [0, -1], [1, 0]]);
  assert.match(lost().why, /looks again tomorrow/);
  // With wool for a bed and no wood: never a walk at night or as the run winds down.
  const woolly = state({ wood_tried: [...r.WOODS], homeless_holes: r.HOLE_SPOTS });
  assert.equal(r.decide(obs({ home: null, inv: { white_wool: 3 }, time: NIGHT }), woolly).verb, "wait");
  assert.equal(r.decide(obs({ home: null, inv: { white_wool: 3 } }), woolly, true).verb, "stop");
  assert.equal(r.decide(obs({ home: null, inv: { white_wool: 3 } }), woolly).verb, "go_to");
  // A new day: the sheep looked for first, then the legs again.
  r.decide(obs({ home: null, inv: {}, time: NIGHT }), st);
  assert.equal(lost().verb, "shear");
  Object.assign(st, { shear_tries: 8, wood_tried: [...r.WOODS] });
  assert.equal(lost().verb, "go_to");
});

test("a sheep that ran off the points' area spends no try: the shear is sent again", () => {
  const st = state({ shear_tries: 2 });
  const s = r.step("shear", {}, { bedmake: true, seen: true });
  r.learn(s, { status: "failed", outcome: "the sheep ran past the protected points' area" }, st);
  assert.equal(st.shear_tries, 2);
  r.learn(s, { status: "failed", outcome: "the sheep went near a protected point" }, st);
  assert.equal(st.shear_tries, 3);
  // A few a day: past that, each one counts.
  for (let i = 1; i < r.RAN_PAST_FREE; i++) r.learn(s, { status: "failed", outcome: "the sheep ran past the protected points' area" }, st);
  assert.equal(st.shear_tries, 3);
  r.learn(s, { status: "failed", outcome: "the sheep ran past the protected points' area" }, st);
  assert.equal(st.shear_tries, 4);
});

test("wool and no trees: the day's legs spent, it digs in and looks again tomorrow", () => {
  // Trial 52: three wool, a plain with no trees, and the run stopped at noon.
  const st = state({ shear_tries: 1, wood_tried: [...r.WOODS], wood_roams: r.WOOD_ROAMS });
  const wait = r.decide(obs({ home: null, inv: { white_wool: 3 } }), st);
  assert.deepEqual([wait.verb, wait.why], ["wait", "no trees found today: it digs in at dusk and looks again tomorrow"]);
  // The night passes in a hole: a new day's legs, and a day counted toward SHEEP_DAYS.
  const hole = r.decide(obs({ home: null, inv: { white_wool: 3 }, time: NIGHT }), st);
  assert.equal(hole.verb, "hole_up");
  r.learn(hole, { status: "done", outcome: "out" }, st);
  r.decide(obs({ home: null, inv: { white_wool: 3 } }), st);
  // (Its trees looked for again by the hole first: no leg walked yet.)
  assert.deepEqual([st.wood_roams, st.sheep_days], [0, 1]);
  // The last day spent too: a stop that says why.
  Object.assign(st, { wood_roams: r.WOOD_ROAMS, sheep_days: r.SHEEP_DAYS - 1, wood_tried: [...r.WOODS] });
  assert.match(r.decide(obs({ home: null, inv: { white_wool: 3 } }), st).why, /no trees after 16 walks/);
});

test("a hole refused for want of a cover: dirt first, then the hole again", () => {
  const st = state({ shear_tries: 8 });
  const dark = (inv = {}) => r.decide(obs({ home: null, inv, time: NIGHT }), st);
  const hole = dark();
  r.learn(hole, { status: "refused", why: "needs a plain block (cobblestone, dirt) to cover the hole with" }, st);
  const dig = dark();
  assert.deepEqual([dig.verb, dig.args], ["collect", { block: "dirt", count: 2 }]);
  r.learn(dig, { status: "failed", outcome: "none in reach" }, st);
  const grass = dark();
  assert.deepEqual([grass.verb, grass.args.block], ["collect", "grass_block"]);
  r.learn(grass, { status: "done", picked: { dirt: 2 } }, st);
  assert.equal(st.cover_need, false);
  // The walk on to the next spot, then its hole.
  assert.equal(dark({ dirt: 2 }).verb, "go_to");
  assert.equal(dark({ dirt: 2 }).verb, "hole_up");
});

test("a homeless night's spots: each walk on is further than the last", () => {
  const st = state({ shear_tries: 8 });
  const dark = () => r.decide(obs({ home: null, inv: {}, time: NIGHT }), st);
  const legs = [];
  for (let i = 0; i < r.HOLE_SPOTS - 1; i++) {
    const hole = dark();
    assert.equal(hole.verb, "hole_up");
    r.learn(hole, { status: "refused", why: "stand on solid ground to dig a hole" }, st);
    const walk = dark();
    legs.push(Math.hypot(walk.args.x - 101.5, walk.args.z - 201.5));
  }
  assert.deepEqual(legs, [8, 16, 24, 32, 40, 48, 48]);
});

test("no home: its spare hours make a table, then a wooden sword and pickaxe", () => {
  const st = state({ shear_tries: 8 });
  const lost = (inv, kw = {}) => r.decide(obs({ home: null, inv, ...kw }), st);
  assert.deepEqual(lost({}).args, { block: "oak_log", count: 2 });
  assert.deepEqual(lost({ oak_log: 3 }).args, { item: "oak_planks", count: 4 });
  // 14 planks: table 4, sword 2, pickaxe 3, sticks 2, and the bed's 3 kept back.
  assert.deepEqual(lost({ oak_planks: 14 }).args, { item: "crafting_table", count: 1 });
  const put = lost({ oak_planks: 10, crafting_table: 1 });
  assert.deepEqual([put.verb, put.args.block, put.station], ["place", "crafting_table", true]);
  r.learn(put, { status: "done", at: { x: 102, y: 64, z: 201 } }, st);
  assert.deepEqual(lost({ oak_planks: 10 }).args, { item: "stick", count: 4 });
  assert.deepEqual(lost({ oak_planks: 8, stick: 4 }).args, { item: "wooden_sword", count: 1 });
  assert.deepEqual(lost({ oak_planks: 6, stick: 3, wooden_sword: 1 }).args, { item: "wooden_pickaxe", count: 1 });
  // Far from its table: walked back to it.
  assert.equal(lost({ oak_planks: 6, stick: 3, wooden_sword: 1 }, { pos: { x: 140.5, y: 64, z: 201.5 } }).verb, "go_to");
  // Both made, and the bed's planks in hand: the wait for tomorrow's look.
  assert.match(lost({ oak_planks: 3, wooden_sword: 1, wooden_pickaxe: 1 }).why, /looks again tomorrow/);
  // Its table lost: the failed craft forgets it, and it makes another.
  const sword = lost({ oak_planks: 6, stick: 3, wooden_sword: 1 });
  r.learn(sword, { status: "failed", why: "wooden_pickaxe needs a crafting table within 4 blocks" }, st);
  assert.equal(st.bm_table, null);
  assert.deepEqual(lost({ oak_planks: 6, stick: 3, wooden_sword: 1 }).args, { block: "oak_log", count: 2 });
  // A refused place: no camp, the old day's path.
  const st2 = state({ shear_tries: 8, bm_failed: true });
  assert.match(r.decide(obs({ home: null, inv: { oak_planks: 7 } }), st2).why, /looks again tomorrow/);
  // Every kind of wood tried: nothing left to make tools from.
  const st3 = state({ shear_tries: 8, wood_tried: [...r.WOODS], wood_roams: r.WOOD_ROAMS });
  assert.match(r.decide(obs({ home: null, inv: {} }), st3).why, /looks again tomorrow/);
});

test("no home after a death: its things picked up by day before a bed is made", () => {
  const st = state({ recover: true });
  assert.equal(r.decide(obs({ home: null, inv: {} }), st).verb, "recover");
  r.learn(r.step("recover"), { status: "done", outcome: "picked up 8" }, st);
  assert.equal(r.decide(obs({ home: null, inv: {} }), st).verb, "shear");
  // By night, not out to where it died.
  const night = state({ recover: true });
  assert.equal(r.decide(obs({ home: null, inv: {}, time: NIGHT }), night).verb, "hole_up");
  assert.equal(night.recover, false);
});
