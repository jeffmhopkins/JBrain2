---
name: bot_mine_to
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    x:
      type: integer
      description: The block's x.
    y:
      type: integer
      description: The block's y, up to 48 below the bot or 8 above it.
    z:
      type: integer
      description: The block's z. Up to 24 blocks across from the bot each way.
  required: [x, y, z]
---
Dig to one block the bot knows of, such as an iron ore buried in stone that a strip
mine, a look or the blocks list named: a stair down (or up) and a tunnel to it, by the
strip mine's rules (only stone, dirt, gravel and ores, with the best tool carried, and it
stops at lava, water, a cave, a build or a protected spot). It breaks the block, picks up
its drop, and walks back to where it began. It says whether it `reached` the block, what
it picked up, and the ores it saw on the way.
