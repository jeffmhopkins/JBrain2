---
name: bot_craft
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    item:
      type: string
      description: What to make, like planks, stick, crafting_table or wooden_pickaxe.
    count:
      type: integer
      description: How many to make, 1 to 64.
  required: [item, count]
---
Craft an item from what the bot carries. The body knows the recipes; you only name the
item. Tools, a furnace and a chest need a crafting table within 4 blocks. It says what
it made, or which input is missing and how many.
