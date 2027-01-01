// A stand-in for @minecraft/server-gametest, enough of it to run the bot pack's bot.js
// (docs/plans/MINECRAFT_BOT_PLAN.md §B0, §B1a): spawnSimulatedPlayer and a SimulatedPlayer
// that moves only when a test moves it, or, with `auto` on, arrives where it was sent and
// picks up what lies there, as walking over a drop does in the game. The supervisor's
// test_minecraft_jbrain_bot.py installs it as node_modules/@minecraft/server-gametest
// beside fake_server.mjs.
import { ItemStack, Player, sim, system } from "@minecraft/server";

let next = 1;

// What breaking a block leaves, for the blocks the tests break (the game's loot tables).
const DROPS = { "minecraft:stone": "minecraft:cobblestone", "minecraft:iron_ore": "minecraft:raw_iron" };
// Hunger each food the tests feed gives back.
const FOOD = { "minecraft:bread": 5, "minecraft:cooked_beef": 8, "minecraft:apple": 4 };
// What a player's block replaces where it stands, rather than going on top of.
const REPLACEABLE = new Set(["short_grass", "fern", "leaf_litter", "snow_layer"]);

export class SimulatedPlayer extends Player {
  constructor(name, dimension, gameMode) {
    super(name, `-${4294967296 + next++}`, dimension);
    this.gameMode = gameMode;
    this.health = { currentValue: 20, effectiveMax: 20 };
    this.hunger = { currentValue: 20 };
    this.navigations = [];
    this.stopped = 0;
    this.disconnected = false;
    this.chats = [];
    this.breaking = [];
    this.uses = [];
    this.respawned = 0;
    // What navigateToLocation answers; a test sets false for a partial path.
    this.fullPath = true;
    // Arrive at once where it is sent (and pick up drops there), or stay put.
    this.auto = false;
    // breakBlock takes the block at once, or leaves it (a test of the break timeout).
    this.breaks = true;
    // moveToLocation's straight walks and the jumps, as told; with `straight` on a move
    // arrives at once (and picks up what lies there), as auto does for a path.
    this.moves = [];
    this.jumps = 0;
    this.impulses = [];
    this.straight = false;
    this.isInWater = false;
  }
  getComponent(name) {
    if (name === "minecraft:health") return this.health;
    if (name === "minecraft:player.hunger") return this.hunger;
    return super.getComponent(name);
  }
  navigateToLocation(location) {
    this.navigations.push({ ...location });
    if (this.fullPath && this.auto) {
      this.location = { ...location };
      this.pickUp();
    }
    return { isFullPath: this.fullPath, path: [] };
  }
  moveToLocation(location, options) {
    this.moves.push({ ...location, ...options });
    if (this.straight) {
      this.location = { ...location };
      this.pickUp();
    }
  }
  jump() {
    this.jumps += 1;
    return true;
  }
  applyImpulse(v) {
    this.impulses.push({ ...v });
  }
  // As the game: an item entity within reach of the player goes into its inventory.
  pickUp() {
    const d = this.dimension;
    d.entities = d.entities.filter((e) => {
      if (e.id !== "minecraft:item") return true;
      const far = Math.hypot(e.loc.x - this.location.x, e.loc.y - this.location.y, e.loc.z - this.location.z) > 1.5;
      if (far) return true;
      this.inventory.addItem(e.item);
      return false;
    });
  }
  // Toward a mob or a player: with `auto` on it arrives a block short of it.
  navigateToEntity(entity) {
    const to = entity.location;
    this.navigations.push({ entity: entity.id ?? entity.name });
    if (this.fullPath && this.auto) {
      const d = Math.hypot(to.x - this.location.x, to.z - this.location.z) || 1;
      this.location = { x: to.x - (to.x - this.location.x) / d, y: to.y, z: to.z - (to.z - this.location.z) / d };
    }
    return { isFullPath: this.fullPath, path: [] };
  }
  lookAtEntity() {}
  // Shears used on a grown sheep in reach, as the game does: sheared, with its wool on the
  // ground beside it (sim.shearGives sets how much; the game drops 1 to 3).
  interactWithEntity(entity) {
    const rec = entity.record;
    this.interacts = (this.interacts ?? 0) + 1;
    const held = this.inventory.getItem(this.selectedSlotIndex)?.typeId;
    const d = Math.hypot(rec.loc.x - this.location.x, rec.loc.y - this.location.y, rec.loc.z - this.location.z);
    if (rec.id !== "minecraft:sheep" || held !== "minecraft:shears" || rec.sheared || rec.baby || d > 3.5) return false;
    if (sim.shearRefused) return false;
    rec.sheared = true;
    this.dimension.dropItem(new ItemStack(`minecraft:${rec.color ?? "white"}_wool`, sim.shearGives ?? 2), { ...rec.loc });
    return true;
  }
  // A hit as the game's, from where the bot stands: the held weapon's damage, and a mob at
  // 0 health is dead and gone.
  attackEntity(entity) {
    this.attacks = (this.attacks ?? 0) + 1;
    const rec = entity.record;
    const d = Math.hypot(rec.loc.x - this.location.x, rec.loc.y - this.location.y, rec.loc.z - this.location.z);
    if (d > 3.5 || rec.dead) return false;
    const held = this.inventory.getItem(this.selectedSlotIndex)?.typeId ?? "";
    rec.health -= /_sword$/.test(held) ? 7 : /_axe$/.test(held) ? 6 : /_pickaxe$/.test(held) ? 3 : 1;
    if (rec.health <= 0) {
      rec.dead = true;
      this.dimension.entities = this.dimension.entities.filter((e) => e !== rec);
      sim.die(entity);
    }
    return true;
  }
  stopMoving() {
    this.stopped += 1;
  }
  lookAtBlock() {}
  breakBlock(loc) {
    this.breaking.push({ ...loc });
    if (!this.breaks) return true;
    const id = this.dimension.getBlock(loc).typeId;
    // Air, not unset: under solid ground an unset block reads as grass again.
    this.dimension.setBlockAt(loc, "minecraft:air");
    const drop = DROPS[id] ?? id;
    if (!/_leaves$/.test(drop)) this.dimension.dropItem(new ItemStack(drop, 1), { x: loc.x + 0.5, y: loc.y, z: loc.z + 0.5 });
    return true;
  }
  stopBreakingBlock() {
    this.stoppedBreaking = (this.stoppedBreaking ?? 0) + 1;
  }
  useItemInSlotOnBlock(slot, loc, face) {
    const it = this.inventory.getItem(slot);
    this.uses.push({ slot, loc: { ...loc }, face });
    // On a side face, against a solid block: placed in the spot that face looks at.
    const SIDES = { North: [0, 0, -1], South: [0, 0, 1], East: [1, 0, 0], West: [-1, 0, 0] };
    if (it && SIDES[face]) {
      const [dx, dy, dz] = SIDES[face];
      this.dimension.setBlockAt({ x: loc.x + dx, y: loc.y + dy, z: loc.z + dz }, it.typeId);
      this.useOne(slot, it);
      return true;
    }
    if (!it || face !== "Up") return false;
    // A replaceable block clicked is replaced in place, as the game does for a player.
    const clicked = this.dimension.getBlock(loc)?.typeId?.replace(/^minecraft:/, "");
    const at = REPLACEABLE.has(clicked) ? { ...loc } : { x: loc.x, y: loc.y + 1, z: loc.z };
    // A test can make the game take the use and place nothing there, as the box saw.
    if (this.placesNothingAt?.has(`${at.x},${at.y},${at.z}`)) return true;
    // Or refuse to replace the cover it was used on.
    if (this.refuseOnCover && REPLACEABLE.has(clicked)) return true;
    this.dimension.setBlockAt(at, it.typeId);
    this.useOne(slot, it);
    return true;
  }
  // A bed, as the game takes it: at night it puts the player to sleep, and the night
  // passes after sim.sleepTicks when sim.nightSkips.
  interactWithBlock(loc, face) {
    this.uses.push({ interact: { ...loc }, face });
    const id = this.dimension.getBlock(loc)?.typeId ?? "";
    if (!/bed$/.test(id) || sim.timeOfDay < 12542) return false;
    this.inBedSince = system.currentTick;
    return true;
  }
  // Moving a sleeper gets it out of bed, as the game does.
  teleport(loc) {
    this.location = { ...loc };
    this.inBedSince = undefined;
  }
  get isSleeping() {
    if (this.inBedSince === undefined) return false;
    if (sim.nightSkips && system.currentTick - this.inBedSince >= sim.sleepTicks) {
      sim.timeOfDay = 0;
      this.inBedSince = undefined;
      return false;
    }
    return true;
  }
  // Eating, all at once: a bite of the food in the slot, and its hunger back.
  useItemInSlot(slot) {
    const it = this.inventory.getItem(slot);
    this.uses.push({ slot });
    if (!it || FOOD[it.typeId] === undefined) return false;
    this.hunger.currentValue = Math.min(20, this.hunger.currentValue + FOOD[it.typeId]);
    this.useOne(slot, it);
    return true;
  }
  stopUsingItem() {}
  useOne(slot, it) {
    if (it.amount > 1) {
      it.amount -= 1;
      this.inventory.setItem(slot, it);
    } else {
      this.inventory.setItem(slot, undefined);
    }
  }
  chat(text) {
    this.chats.push(text);
  }
  respawn() {
    this.respawned += 1;
    this.health.currentValue = 20;
    this.location = { x: 0, y: 64, z: 0 };
    return true;
  }
  disconnect() {
    this.disconnected = true;
    this.isValid = false;
  }
}

/** Test-side record of every spawn, not part of the game API. */
export const gametest = { spawned: [] };

export const spawnSimulatedPlayer = (where, name, gameMode) => {
  // A test's unloaded ground: the game throws for a body spawned there.
  if (sim.refuseSpawnAt?.(where)) throw new Error("LocationInUnloadedChunkError");
  const p = new SimulatedPlayer(name, where.dimension, gameMode);
  p.location = { x: where.x, y: where.y, z: where.z };
  gametest.spawned.push(p);
  return p;
};
