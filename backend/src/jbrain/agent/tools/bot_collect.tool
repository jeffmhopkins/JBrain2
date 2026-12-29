---
name: bot_collect
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    block:
      type: string
      description: The block id to break, like oak_log, stone or iron_ore.
    count:
      type: integer
      description: How many blocks to break, 1 to 64.
  required: [block, count]
---
Break natural blocks of one kind near the bot (within 32 blocks) and pick up what they
drop: logs, leaves, dirt, sand, gravel, stone and its kinds, clay and ores. It uses the
best tool the bot carries, and says how many it broke and picked up, or why it stopped
(none left in range, a better pickaxe needed).
