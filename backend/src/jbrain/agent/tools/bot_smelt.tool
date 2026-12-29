---
name: bot_smelt
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    item:
      type: string
      description: What to smelt (raw_iron, sand) or what to make (iron_ingot, glass).
    count:
      type: integer
      description: How many, 1 to 64.
  required: [item, count]
---
Smelt in a furnace the bot placed within 4 blocks, with the best fuel it carries. It
waits for the items to cook (about 10 seconds each) and takes them out, and says how
many it made or why it stopped (out of fuel, no furnace).
