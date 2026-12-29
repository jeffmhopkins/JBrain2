---
name: bot_strip_mine
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    dir:
      type: string
      enum: [north, south, east, west]
      description: Which way the tunnel runs from the foot of the stairs.
    down:
      type: integer
      description: How many blocks to go down a spiral stair first, 0 to 48. Iron is
        common from about y 16 down to y -24; diamonds below y -50.
    length:
      type: integer
      description: How long the tunnel is, 1 to 32 blocks.
    branch_every:
      type: integer
      description: A side branch to each side every this many blocks, 2 to 32, or 0
        for none.
    branch_len:
      type: integer
      description: How long each side branch is, 0 to 4 blocks.
  required: [dir, down, length]
---
Dig a strip mine from where the bot stands: a spiral stair down, then a two-high tunnel
with side branches, digging only stone, dirt, gravel and ores, with the best tool the bot
carries. It stops early at lava, water, a cave or drop, a block that isn't natural, a
protected spot or a full inventory, and walks back up the stairs to where it began. It
says how many blocks it broke, what it picked up, why it stopped, and the ores it saw
beside the tunnel (with where they are, for a bot_collect next).
