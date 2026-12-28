// The box's bot (jbrain-bot, docs/plans/MINECRAFT_BOT_PLAN.md §B1a) is a SimulatedPlayer,
// and to this pack's hooks it looks like any player: B0 saw it welcomed, handed a
// Tricorder, and its death and spawn point logged. Each hook skips it by the entity id the
// bot pack records when it spawns it, never by its name or a tag, which an operator could
// copy. Stable @minecraft/server only.
//
// The bot pack sends the id itself with `system.sendScriptEvent("jb:botbody", …)` the
// moment it spawns the body. Dynamic properties belong to the pack that set them, so this
// pack can't read the bot pack's record, and a jb:config from the wrapper would be a
// console round trip that lands after the spawn hooks have already run.
const KEY = "jb:bot_ids";
// A few, so a body a script reload left standing is still skipped while it's removed.
export const BOT_IDS_MAX = 4;
const ID = /^-?\d{1,20}$/;

/** The entity id in a `jb:botbody` message, or null. */
export const parseBotBody = (message) => {
  try {
    const raw = JSON.parse(message);
    return typeof raw?.entity === "string" && ID.test(raw.entity) ? raw.entity : null;
  } catch {
    return null;
  }
};

const idsOf = (world) => {
  try {
    const v = JSON.parse(world.getDynamicProperty(KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((id) => typeof id === "string") : [];
  } catch {
    return [];
  }
};

/** Whether an entity is the box's bot. */
export const isBot = (world, entity) => {
  if (!entity) return false;
  try {
    return idsOf(world).includes(entity.id);
  } catch {
    return false;
  }
};

export const initBotSkip = (world, system, sources) => {
  system.afterEvents.scriptEventReceive.subscribe((ev) => {
    if (ev.id !== "jb:botbody") return;
    // Only the server side (the bot pack's script, or the console): an operator's own
    // /scriptevent comes from an entity, and could otherwise hide themselves from Dave.
    if (ev.sourceType !== sources.Server) return;
    const id = parseBotBody(ev.message);
    if (!id) return;
    const ids = [...idsOf(world).filter((x) => x !== id), id].slice(-BOT_IDS_MAX);
    world.setDynamicProperty(KEY, JSON.stringify(ids));
  });
  return (entity) => isBot(world, entity);
};
