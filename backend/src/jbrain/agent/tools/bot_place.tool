---
name: bot_place
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    block:
      type: string
      description: The block id to put down, like crafting_table, furnace or torch.
    x:
      type: number
      description: Where to put it, next to the bot. Leave x, y and z out for just ahead.
    y:
      type: number
      description: The spot's height.
    z:
      type: number
      description: The spot's north-south coordinate.
  required: [block]
---
Put a block from the bot's inventory down, just ahead of it or at a spot next to it.
Use it for a crafting table, a furnace, a chest or a torch. It says where it went, or
why not.
