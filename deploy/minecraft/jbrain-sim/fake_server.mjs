// A stand-in for @minecraft/server, enough of it to run the jbrain pack's main.js
// (plan §M9, §M10, §DW1). Strict where the game is: an item read from a container or an
// equipment slot is a copy, so a change only sticks once it is written back. The
// supervisor's test_minecraft_jbrain_pack.py installs it as node_modules/@minecraft/server.

export const ItemLockMode = { none: "none", inventory: "inventory", slot: "slot" };
export const EquipmentSlot = {
  Head: "Head", Chest: "Chest", Legs: "Legs", Feet: "Feet", Offhand: "Offhand", Mainhand: "Mainhand",
};
export const CommandPermissionLevel = { Any: 0 };
export const CustomCommandParamType = { String: "String" };
export const CustomCommandStatus = { Success: 0, Failure: 1 };
// The bot pack's (jbrain-bot, its own suite bot.test.mjs): 2.x's PascalCase values.
export const GameMode = { Survival: "Survival", Creative: "Creative", Adventure: "Adventure" };
export const Direction = { Up: "Up", Down: "Down", North: "North", South: "South", East: "East", West: "West" };
export const ScriptEventSource = { Block: "Block", Entity: "Entity", NPCDialogue: "NPCDialogue", Server: "Server" };
// The block ids the Tricorder's scan tests use (scan.test.mjs); replicator_fake.mjs has
// its own for the Replicator's tests.
const BLOCK_IDS = new Set([
  "minecraft:air", "minecraft:stone", "minecraft:diamond_ore", "minecraft:deepslate_diamond_ore",
  "minecraft:iron_ore", "minecraft:deepslate_iron_ore", "minecraft:oak_log",
]);
export const BlockTypes = { get: (id) => (BLOCK_IDS.has(id) ? { id } : undefined) };

export class BlockVolume {
  constructor(from, to) {
    this.from = { ...from };
    this.to = { ...to };
  }
}

// Stack caps from the items' max_stack_size, and vanilla's for the ones the tests carry.
const MAX = { "jbrain:power_pack": 16, "jbrain:tricorder": 1, "minecraft:ender_pearl": 16 };

export class ItemStack {
  constructor(typeId, amount = 1) {
    this.typeId = typeId;
    this._amount = amount;
    this.nameTag = undefined;
    this.lockMode = ItemLockMode.none;
    this.keepOnDeath = false;
    this.lore = [];
    this.props = {};
    this.enchants = [];
  }
  setLore(lines) {
    this.lore = [...lines];
  }
  getLore() {
    return [...this.lore];
  }
  // As the game's: everything the stack carries, enchantments and lore included.
  clone() {
    const c = new ItemStack(this.typeId, this._amount);
    Object.assign(c, { nameTag: this.nameTag, lockMode: this.lockMode, keepOnDeath: this.keepOnDeath });
    c.lore = [...this.lore];
    c.props = { ...this.props };
    c.enchants = [...this.enchants];
    return c;
  }
  getDynamicProperty(k) {
    return this.props[k];
  }
  setDynamicProperty(k, v) {
    this.props[k] = v;
  }
  getComponent(name) {
    if (name !== "minecraft:enchantable") return undefined;
    return { hasEnchantment: (id) => this.enchants.includes(id) };
  }
  // As Bedrock: an amount outside 1 to 255 throws; an empty stack is a slot set to
  // undefined, never a stack of 0.
  get amount() {
    return this._amount;
  }
  set amount(n) {
    if (!Number.isInteger(n) || n < 1 || n > 255) throw new RangeError(`amount ${n} is outside 1-255`);
    this._amount = n;
  }
  get maxAmount() {
    return MAX[this.typeId] ?? 64;
  }
  // As Bedrock: everything but the amount must match.
  isStackableWith(other) {
    const a = this.clone();
    const b = other.clone();
    a.amount = b.amount = 1;
    return JSON.stringify(a) === JSON.stringify(b) && a.maxAmount > 1;
  }
  clone() {
    const c = new ItemStack(this.typeId, this.amount);
    Object.assign(c, { nameTag: this.nameTag, lockMode: this.lockMode, keepOnDeath: this.keepOnDeath });
    c.lore = [...this.lore];
    c.props = { ...this.props };
    c.enchants = [...this.enchants];
    return c;
  }
}

class Container {
  constructor(size) {
    this.size = size;
    this.slots = new Array(size).fill(undefined);
    this.failing = new Set();
  }
  // The next write to slot i throws, as Bedrock's can for a player mid-leave.
  failNextWrite(i) {
    this.failing.add(i);
  }
  get emptySlotsCount() {
    return this.slots.filter((s) => !s).length;
  }
  getItem(i) {
    return this.slots[i]?.clone();
  }
  setItem(i, item) {
    if (this.failing.delete(i)) throw new Error(`setItem(${i}) failed`);
    this.slots[i] = item && item.amount > 0 ? item.clone() : undefined;
  }
  // As Bedrock: tops up matching stacks first, then the first empty slot; the remainder
  // comes back.
  swapItems(i, j, other) {
    const a = this.slots[i];
    this.slots[i] = other.slots[j];
    other.slots[j] = a;
  }
  addItem(item) {
    let left = item.amount;
    for (const s of this.slots) {
      if (!s || left === 0 || !s.isStackableWith(item)) continue;
      const n = Math.min(s.maxAmount - s.amount, left);
      if (n > 0) {
        s.amount += n;
        left -= n;
      }
    }
    while (left > 0) {
      const i = this.slots.findIndex((s) => !s);
      const rest = item.clone();
      rest.amount = left;
      if (i < 0) return rest;
      rest.amount = Math.min(left, rest.maxAmount);
      this.slots[i] = rest;
      left -= rest.amount;
    }
    return undefined;
  }
}

// The bot pack's smelt (§B1b): what the fake furnace cooks, and how many items a fuel cooks.
const COOKS = {
  "minecraft:raw_iron": "minecraft:iron_ingot", "minecraft:sand": "minecraft:glass",
  "minecraft:oak_log": "minecraft:charcoal", "minecraft:beef": "minecraft:cooked_beef",
};
const BURNS = {
  "minecraft:coal": 8, "minecraft:charcoal": 8, "minecraft:oak_planks": 1.5, "minecraft:oak_log": 1.5,
  "minecraft:stick": 0.5,
};

/** A furnace's container as Bedrock orders it: 0 input, 1 fuel, 2 output. `cook()` is one
 * item's worth of cooking, which the sim's clock runs every `sim.cookTicks`; the block is
 * `lit_furnace` while it has heat left, as the game swaps it. */
class Furnace extends Container {
  constructor(light) {
    super(3);
    this.heat = 0;
    this.light = light;
  }
  cook() {
    this.cookOne();
    this.light(this.heat > 0);
  }
  cookOne() {
    const input = this.slots[0];
    const out = COOKS[input?.typeId];
    if (!out) return;
    const done = this.slots[2];
    if (done && (done.typeId !== out || done.amount >= 64)) return;
    // Fuel is burned until there is heat for a whole item; short of that nothing cooks.
    while (this.heat < 1 && this.slots[1] && BURNS[this.slots[1].typeId]) {
      this.heat += BURNS[this.slots[1].typeId];
      if (this.slots[1].amount > 1) this.slots[1].amount -= 1;
      else this.slots[1] = undefined;
    }
    if (this.heat < 1) return;
    this.heat -= 1;
    if (input.amount > 1) input.amount -= 1;
    else this.slots[0] = undefined;
    if (done) done.amount += 1;
    else this.slots[2] = new ItemStack(out, 1);
  }
}

let entityIds = 1;

export class Dimension {
  constructor(id = "minecraft:overworld") {
    this.id = id;
    this.heightRange = { min: -64, max: 320 };
    this.spawned = []; // {item, loc}
    this.entities = []; // {id, loc}
    this.blocks = new Map(); // "x,y,z" -> typeId; anything else is air
    this.getBlocksCalls = [];
    this.commands = []; // runCommand's lines, for the bot pack's ticking area
    // The bot pack's walks stand on the ground: a column with no block set tops out here.
    this.groundY = 63;
    // getBlock reads that ground as air unless this is on: the place tests lean on an empty
    // spot under the bot, the direct-move tests on ground that stops a fall.
    this.solidGround = false;
    this.containers = new Map(); // "x,y,z" -> a block's container (a furnace)
  }
  // A furnace with its container, as a block the bot placed would be.
  placeFurnace(loc) {
    this.setBlockAt(loc, "minecraft:furnace");
    const k = `${loc.x},${loc.y},${loc.z}`;
    const f = new Furnace((lit) => {
      if (this.blocks.get(k)?.endsWith("furnace")) this.blocks.set(k, lit ? "minecraft:lit_furnace" : "minecraft:furnace");
    });
    this.containers.set(k, f);
    return f;
  }
  // A chest with its 27 slots.
  placeChest(loc, size = 27) {
    this.setBlockAt(loc, "minecraft:chest");
    const c = new Container(size);
    this.containers.set(`${loc.x},${loc.y},${loc.z}`, c);
    return c;
  }
  cookAll() {
    for (const [k, c] of this.containers) if (this.blocks.get(k)?.endsWith("furnace")) c.cook();
  }
  // A mob a test spawns, with a health and an id; getEntities hands out live views of it.
  spawnMob(typeId, loc, extra = {}) {
    const e = { id: typeId, loc: { ...loc }, uid: `m${entityIds++}`, health: 20, ...extra };
    this.entities.push(e);
    return e;
  }
  // The live view of an entity record, as the game's Entity: its location, validity and
  // health read the record each time.
  handle(e) {
    const dim = this;
    return {
      id: e.uid,
      typeId: e.id,
      get nameTag() {
        return e.nameTag;
      },
      get location() {
        return { ...e.loc };
      },
      get isValid() {
        return !e.dead && dim.entities.includes(e);
      },
      dimension: dim,
      getComponent: (n) => {
        if (n === "minecraft:item" && e.item) return { itemStack: e.item.clone() };
        if (n === "minecraft:health" && e.health !== undefined) return { currentValue: e.health };
        if (n === "minecraft:tameable" && e.tamed !== undefined) return { isTamed: e.tamed };
        if (n === "minecraft:is_sheared" && e.sheared) return {};
        if (n === "minecraft:is_baby" && e.baby) return {};
        return undefined;
      },
      record: e,
    };
  }
  // Ticking areas as the game keeps them: an add of a name in use, or removed this same
  // tick, is refused (a count of 0), and at most sim.areasMax are kept.
  runCommand(line) {
    this.commands.push(line);
    const add = /^tickingarea add circle .* (\S+)$/.exec(line);
    const remove = /^tickingarea remove (\S+)$/.exec(line);
    sim.areas ??= new Map();
    if (add) {
      const was = sim.areas.get(add[1]);
      if (was && (was.live || was.removedAt === now)) return { successCount: 0 };
      if ([...sim.areas.values()].filter((a) => a.live).length >= (sim.areasMax ?? 10)) return { successCount: 0 };
      sim.areas.set(add[1], { live: true, line });
    }
    if (remove) {
      const was = sim.areas.get(remove[1]);
      if (!was?.live) return { successCount: 0 };
      sim.areas.set(remove[1], { live: false, removedAt: now });
    }
    return { successCount: 1 };
  }
  // The highest block in a column: a set one, else the plain ground at groundY.
  getTopmostBlock({ x, z }) {
    let top;
    for (const [k, t] of this.blocks) {
      const [bx, by, bz] = k.split(",").map(Number);
      if (bx === Math.floor(x) && bz === Math.floor(z) && (top === undefined || by > top.y)) top = { y: by, t };
    }
    if (!top || top.y < this.groundY) top = { y: this.groundY, t: "minecraft:grass_block" };
    return { typeId: top.t, location: { x: Math.floor(x), y: top.y, z: Math.floor(z) } };
  }
  // A test placing a block (undefined for air).
  setBlockAt(loc, typeId) {
    const k = `${loc.x},${loc.y},${loc.z}`;
    if (typeId) this.blocks.set(k, typeId);
    else this.blocks.delete(k);
  }
  getBlock(loc) {
    const k = `${Math.floor(loc.x)},${Math.floor(loc.y)},${Math.floor(loc.z)}`;
    const box = this.containers.get(k);
    return {
      typeId: this.blocks.get(k) ?? (this.solidGround && Math.floor(loc.y) <= this.groundY ? "minecraft:grass_block" : "minecraft:air"),
      location: { ...loc },
      isWaterlogged: this.waterlogged?.has(k) ?? false,
      getComponent: (n) => (n === "minecraft:inventory" && box && this.blocks.has(k) ? { container: box } : undefined),
    };
  }
  // The game's getBlocks for the filter the pack passes: the locations in the volume
  // (inclusive) of the included types, as a ListBlockVolume's iterator.
  getBlocks(volume, { includeTypes = [] } = {}, allowUnloadedChunks = false) {
    this.getBlocksCalls.push({ volume, includeTypes, allowUnloadedChunks });
    const lo = (k) => Math.min(volume.from[k], volume.to[k]);
    const hi = (k) => Math.max(volume.from[k], volume.to[k]);
    const hits = [];
    for (const [k, t] of this.blocks) {
      const [x, y, z] = k.split(",").map(Number);
      const inside = [["x", x], ["y", y], ["z", z]].every(([a, v]) => v >= lo(a) && v <= hi(a));
      if (inside && includeTypes.includes(t)) hits.push({ x, y, z });
    }
    return { getBlockLocationIterator: () => hits[Symbol.iterator]() };
  }
  spawnItem(item, loc) {
    this.spawned.push({ item: item.clone(), loc: { ...loc } });
  }
  spawnEntity(id, loc) {
    this.entities.push({ id, loc: { ...loc } });
  }
  spawnParticle(id, loc) {
    (this.particles ??= []).push({ id, loc: { ...loc } });
  }
  // The game's query, for the options the pack passes: a type, the nearest `closest`
  // within `maxDistance` of `location`.
  getEntities({ type, location, closest, maxDistance } = {}) {
    const d = (e) => Math.hypot(e.loc.x - location.x, e.loc.y - location.y, e.loc.z - location.z);
    return this.entities
      .filter((e) => (!type || e.id === type) && (!maxDistance || d(e) <= maxDistance))
      .sort((a, b) => d(a) - d(b))
      .slice(0, closest ?? Infinity)
      // An item entity's stack (`dropItem` below) reads as 2.0.0's minecraft:item component.
      .map((e) => this.handle(e));
  }
  // A stack lying on the ground: an item entity the pack's look-around can find.
  dropItem(item, loc) {
    this.entities.push({ id: "minecraft:item", loc: { ...loc }, item: item.clone(), uid: `i${entityIds++}` });
  }
}

export class Player {
  constructor(name, id, dim) {
    this.name = name;
    this.id = id;
    this.typeId = "minecraft:player";
    this.dimension = dim;
    this.location = { x: 0, y: 64, z: 0 };
    this.view = { x: 0, y: 0, z: -1 }; // facing north
    this.isOnGround = true;
    this.selectedSlotIndex = 0;
    this.level = 0;
    this.inventory = new Container(36);
    this.equipment = {};
    this.props = {};
    this.messages = [];
    this.sounds = [];
    this.actionbar = [];
    this.titles = []; // {title, subtitle, ...}
    this.fades = [];
    this.particles = [];
    this.isValid = true; // false once they leave, as 2.0.0's property
    this.onScreenDisplay = {
      setActionBar: (t) => this.actionbar.push(t),
      setTitle: (title, opts = {}) => this.titles.push({ title, ...opts }),
    };
    this.camera = { fade: (opts) => this.fades.push(opts) };
  }
  spawnParticle(id, loc) {
    this.particles.push({ id, loc: { ...loc } });
  }
  getComponent(name) {
    if (name === "minecraft:inventory") return { container: this.inventory };
    if (name === "minecraft:equippable") {
      return {
        getEquipment: (slot) => this.equipment[slot]?.clone(),
        setEquipment: (slot, item) => {
          this.equipment[slot] = item ? item.clone() : undefined;
        },
      };
    }
    return undefined;
  }
  getViewDirection() {
    return { ...this.view };
  }
  getSpawnPoint() {
    return this.spawnPoint;
  }
  setSpawnPoint(p) {
    this.spawnPoint = p;
  }
  getDynamicProperty(k) {
    return this.props[k];
  }
  setDynamicProperty(k, v) {
    if (v === undefined) delete this.props[k];
    else this.props[k] = v;
  }
  sendMessage(t) {
    this.messages.push(t);
  }
  playSound(id) {
    this.sounds.push(id);
  }
  resetLevel() {
    this.level = 0;
  }
}

const subs = { die: [], spawn: [], script: [], startup: [], interact: [], break: [], leave: [], hurt: [], explode: [] };
const intervals = [];
let queued = [];
// runTimeout's clock: nothing due runs until a test advances it (sim.advance).
let now = 0;
let timers = [];
const props = new Map();
let players = [];
let commands = new Map();
const blockComponents = new Map();
const rules = { keepInventory: false };

export const world = {
  afterEvents: {
    entityDie: { subscribe: (fn) => subs.die.push(fn) },
    entityHurt: { subscribe: (fn) => subs.hurt.push(fn) },
    explosion: { subscribe: (fn) => subs.explode.push(fn) },
    playerSpawn: { subscribe: (fn) => subs.spawn.push(fn) },
    playerLeave: { subscribe: (fn) => subs.leave.push(fn) },
    playerInteractWithBlock: { subscribe: (fn) => subs.interact.push(fn) },
    playerBreakBlock: { subscribe: (fn) => subs.break.push(fn) },
    // The No-Spawn Beacon's (beacon.test.mjs drives it with its own stand-in); its
    // playerBreakBlock is the wormhole gates' one above.
    entitySpawn: { subscribe: () => {} },
    playerInteractWithEntity: { subscribe: () => {} },
    playerPlaceBlock: { subscribe: () => {} },
  },
  getDynamicProperty: (k) => props.get(k),
  getDynamicPropertyIds: () => [...props.keys()],
  setDynamicProperty: (k, v) => (v === undefined ? props.delete(k) : props.set(k, v)),
  getAllPlayers: () => [...players],
  getDefaultSpawnLocation: () => ({ x: 0, y: 64, z: 0 }),
  getTimeOfDay: () => sim.timeOfDay,
  gameRules: rules,
};

export const system = {
  afterEvents: { scriptEventReceive: { subscribe: (fn) => subs.script.push(fn) } },
  beforeEvents: { startup: { subscribe: (fn) => subs.startup.push(fn) } },
  run: (fn) => queued.push(fn),
  runInterval: (fn) => intervals.push(fn),
  // As the game, a script's own scriptevent reaches every pack from the Server source.
  sendScriptEvent: (id, message) => sim.scriptevent(id, message, "Server"),
  runTimeout: (fn, ticks = 1) => timers.push({ due: now + Math.max(1, ticks), fn }),
  get currentTick() {
    return now;
  },
};

/** Test-side controls, not part of the game API. */
export const sim = {
  logs: [],
  joinTicks: 3,
  timeOfDay: 1000,
  // Whether a bed's sleeper alone skips the night (the game's playersSleepingPercentage
  // with nobody else on), and after how many ticks in bed.
  nightSkips: true,
  sleepTicks: 40,
  // A furnace cooks one item every 10 s, as the game's does.
  cookTicks: 200,
  overworld: new Dimension(),
  reset() {
    props.clear();
    players = [];
    queued = [];
    timers = [];
    rules.keepInventory = false;
    sim.logs.length = 0;
    sim.overworld = new Dimension();
    sim.areas = new Map();
    sim.areasMax = 10;
  },
  startup() {
    commands = new Map();
    for (const fn of subs.startup) {
      fn({
        customCommandRegistry: { registerCommand: (def, cb) => commands.set(def.name, { def, cb }) },
        blockComponentRegistry: { registerCustomComponent: (name, c) => blockComponents.set(name, c) },
      });
    }
  },
  command: (name) => commands.get(name),
  blockComponent: (name) => blockComponents.get(name),
  player(name, id) {
    const p = new Player(name, id, sim.overworld);
    players.push(p);
    return p;
  },
  flush() {
    while (queued.length) queued.shift()();
  },
  // Tick by tick, so a timeout set by a timeout lands on its own tick.
  advance(ticks) {
    for (let i = 0; i < ticks; i++) {
      now += 1;
      const due = timers.filter((t) => t.due <= now);
      timers = timers.filter((t) => t.due > now);
      for (const t of due) t.fn();
      sim.flush();
      if (now % sim.cookTicks === 0) sim.overworld.cookAll();
    }
  },
  // As the game: the entity goes invalid, then the after-event names who left.
  leave(player) {
    player.isValid = false;
    players = players.filter((p) => p !== player);
    for (const fn of subs.leave) fn({ playerId: player.id, playerName: player.name });
  },
  // sim.join brings a player who left back, valid again.
  join(player) {
    player.isValid = true;
    players.push(player);
  },
  // A first spawn's waking waits a few ticks for the bot's id (botskip.js), so a join
  // here runs those ticks too; a test's clock then starts where the welcome does.
  spawn(player, initialSpawn) {
    for (const fn of subs.spawn) fn({ player, initialSpawn });
    sim.flush();
    if (initialSpawn) sim.advance(sim.joinTicks);
  },
  // As the game: a blast in `dim` took these blocks.
  explode(dim, locs) {
    for (const fn of subs.explode) {
      fn({ dimension: dim, getImpactedBlocks: () => locs.map((l) => ({ location: { ...l }, dimension: dim })) });
    }
  },
  // As the game: an entity took damage from `by` (an entity view, or undefined).
  hurt(entity, by, damage = 3) {
    for (const fn of subs.hurt) fn({ hurtEntity: entity, damage, damageSource: { cause: "entityAttack", damagingEntity: by } });
  },
  die(player) {
    for (const fn of subs.die) fn({ deadEntity: player, damageSource: { cause: "fall" } });
    sim.flush();
  },
  interact(ev) {
    for (const fn of subs.interact) fn(ev);
  },
  breakBlock(ev) {
    for (const fn of subs.break) fn(ev);
  },
  // From the console unless a test says otherwise, as the wrapper sends every one.
  scriptevent(id, message, sourceType = "Server") {
    for (const fn of subs.script) fn({ id, message, sourceType });
  },
  tick() {
    for (const fn of intervals) fn();
  },
  props,
  rules,
};

const realLog = console.log;
console.log = (...a) => {
  sim.logs.push(a.join(" "));
  if (process.env.JB_SIM_ECHO) realLog(...a);
};
