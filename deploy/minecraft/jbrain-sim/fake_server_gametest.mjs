// A stand-in for @minecraft/server-gametest, enough of it to run the bot pack's bot.js
// (docs/plans/MINECRAFT_BOT_PLAN.md §B0): spawnSimulatedPlayer and a SimulatedPlayer
// that only moves when a test moves it. The supervisor's test_minecraft_jbrain_bot.py
// installs it as node_modules/@minecraft/server-gametest beside fake_server.mjs.
import { Player } from "@minecraft/server";

let next = 1;

export class SimulatedPlayer extends Player {
  constructor(name, dimension, gameMode) {
    super(name, `-${4294967296 + next++}`, dimension);
    this.gameMode = gameMode;
    this.health = { currentValue: 20, effectiveMax: 20 };
    this.navigations = [];
    this.stopped = 0;
    this.disconnected = false;
    // What navigateToLocation answers; a test sets false for a partial path.
    this.fullPath = true;
  }
  getComponent(name) {
    if (name === "minecraft:health") return this.health;
    return super.getComponent(name);
  }
  navigateToLocation(location) {
    this.navigations.push({ ...location });
    return { isFullPath: this.fullPath, path: [] };
  }
  stopMoving() {
    this.stopped += 1;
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
