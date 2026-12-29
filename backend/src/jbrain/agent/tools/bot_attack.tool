---
name: bot_attack
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    mob:
      type: string
      description: The hostile mob's id, like zombie, skeleton or spider.
  required: [mob]
---
Fight the nearest hostile mob of that kind within 16 blocks with the best weapon the
bot carries, until it dies, gets away, or the bot's health runs low. Only hostile mobs:
never a player, a villager, a pet or a named mob.
