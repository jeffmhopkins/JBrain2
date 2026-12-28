// The bot's body (docs/plans/MINECRAFT_BOT_PLAN.md §B0): one Mojang SimulatedPlayer,
// driven by `scriptevent jb:bot {json}` from the server console and answering with one
// `[jbrain] {"ev":"bot",…}` line per outcome. Beta script modules, so this pack goes
// only into a test world with Beta APIs on; the stable jbrain pack never depends on it.
import { system, world, GameMode, ScriptEventSource } from "@minecraft/server";
import { spawnSimulatedPlayer } from "@minecraft/server-gametest";
import { BOT_NAME, CHECK_TICKS, botLine, fromServer, idOf, observation, parseBot, walkStart,
  walkStep } from "./bot_rules.js";

// Every line goes through JSON.stringify, so no text reaches the console unescaped.
const emit = (ev) => console.log(`[jbrain] ${JSON.stringify(ev)}`);
const reply = (id, status, fields) => emit(botLine(id, status, fields));

// The bot is known by its entity id, never its name or a tag, which an operator could
// copy with /tag or a renamed player. The id outlives a script reload; the handle doesn't.
const BOT_ID = "jb:bot:id";
let bot;
let walking;

const live = () => {
  if (!bot) return undefined;
  try {
    if (bot.isValid && bot.id === world.getDynamicProperty(BOT_ID)) return bot;
  } catch {
    // An entity that went away mid-read reads as no bot.
  }
  return undefined;
};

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

const ops = {
  spawn(q) {
    if (live()) return reply(q.id, "failed", { why: "already spawned" });
    // A script /reload drops the handle but may leave the old body standing: found by
    // its recorded id, it is taken away before a second JB-Bot appears.
    const left = removeLeftover();
    const dimension = world.getDimension("minecraft:overworld");
    const at = spawnPoint(q.at, dimension);
    bot = spawnSimulatedPlayer({ dimension, ...at }, BOT_NAME, GameMode.Survival);
    world.setDynamicProperty(BOT_ID, bot.id);
    reply(q.id, "done", left ? { entity: bot.id, at, removed: left } : { entity: bot.id, at });
  },
  despawn(q) {
    const b = live();
    walking = undefined;
    world.setDynamicProperty(BOT_ID, undefined);
    bot = undefined;
    if (!b) return reply(q.id, "failed", { why: "no bot" });
    b.disconnect();
    reply(q.id, "done");
  },
  go_to(q) {
    const b = live();
    if (!b) return reply(q.id, "failed", { why: "no bot" });
    if (walking) return reply(q.id, "failed", { why: `busy with ${walking.id}` });
    const nav = b.navigateToLocation(q.to);
    walking = { id: q.id, walk: walkStart(q.to, b.location, system.currentTick) };
    reply(q.id, "running", { full_path: Boolean(nav?.isFullPath) });
    const mine = walking;
    const check = () => {
      if (walking !== mine) return;
      const now = live();
      if (!now) {
        walking = undefined;
        return reply(q.id, "failed", { why: "the bot is gone" });
      }
      const { walk, outcome } = walkStep(mine.walk, now.location, system.currentTick);
      mine.walk = walk;
      if (!outcome) return system.runTimeout(check, CHECK_TICKS);
      walking = undefined;
      now.stopMoving();
      const { x, y, z } = now.location;
      reply(q.id, outcome === "arrived" ? "done" : "failed", { outcome, at: { x, y, z } });
    };
    system.runTimeout(check, CHECK_TICKS);
  },
  observe(q) {
    const b = live();
    if (!b) return reply(q.id, "failed", { why: "no bot" });
    const health = b.getComponent("minecraft:health");
    const inv = b.getComponent("minecraft:inventory")?.container;
    const items = [];
    for (let i = 0; inv && i < inv.size; i++) {
      const it = inv.getItem(i);
      if (it) items.push({ typeId: it.typeId, amount: it.amount });
    }
    const obs = observation({
      pos: b.location,
      dim: b.dimension.id,
      health: health?.currentValue ?? 0,
      maxHealth: health?.effectiveMax ?? 20,
      items,
    });
    reply(q.id, "done", { obs });
  },
};

system.afterEvents.scriptEventReceive.subscribe((ev) => {
  if (ev.id !== "jb:bot") return;
  if (!fromServer(ev, ScriptEventSource)) {
    // No id echoed: a forged source mustn't be able to answer a request it didn't make.
    return reply(null, "refused", { why: "only the server console drives the bot" });
  }
  let q;
  try {
    q = parseBot(ev.message);
  } catch (e) {
    return reply(idOf(ev.message), "refused", { why: String(e.message ?? e) });
  }
  try {
    ops[q.op](q);
  } catch (e) {
    reply(q.id, "failed", { why: String(e?.message ?? e).slice(0, 200) });
  }
});
