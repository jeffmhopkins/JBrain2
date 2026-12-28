// A stand-in for @minecraft/server-gametest, enough of it to run the bot pack's bot.js
// (docs/plans/MINECRAFT_BOT_PLAN.md §B0, §B1a): spawnSimulatedPlayer and a SimulatedPlayer
// that moves only when a test moves it, or, with `auto` on, arrives where it was sent and
// picks up what lies there, as walking over a drop does in the game. The supervisor's
// test_minecraft_jbrain_bot.py installs it as node_modules/@minecraft/server-gametest
// beside fake_server.mjs.
import { ItemStack, Player } from "@minecraft/server";

let next = 1;

// What breaking a block leaves, for the blocks the tests break (the game's loot tables).
const DROPS = { "minecraft:stone": "minecraft:cobblestone", "minecraft:iron_ore": "minecraft:raw_iron" };
// Hunger each food the tests feed gives back.
const FOOD = { "minecraft:bread": 5, "minecraft:cooked_beef": 8, "minecraft:apple": 4 };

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
  stopMoving() {
    this.stopped += 1;
  }
  lookAtBlock() {}
  breakBlock(loc) {
    this.breaking.push({ ...loc });
    if (!this.breaks) return true;
    const id = this.dimension.getBlock(loc).typeId;
    this.dimension.setBlockAt(loc, undefined);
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
    if (!it || face !== "Up") return false;
    this.dimension.setBlockAt({ x: loc.x, y: loc.y + 1, z: loc.z }, it.typeId);
    this.useOne(slot, it);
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
  const p = new SimulatedPlayer(name, where.dimension, gameMode);
  p.location = { x: where.x, y: where.y, z: where.z };
  gametest.spawned.push(p);
  return p;
};
