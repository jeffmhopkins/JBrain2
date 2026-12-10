---
name: rpg_game_log
version: 1
permission: web
params:
  type: object
  properties:
    game_id:
      type: integer
      description: The game's id, from rpg_campaigns.
    offset:
      type: integer
      description: Where to read from, in characters. Leave it out to read the newest part.
  required: [game_id]
---
A game's table log up to now: who is at the table, the scene, earlier scenes in short, the
people met, then the log itself (the referee's narration, what each player said and did, and
every roll). It opens at the newest part; the reply names the offset that reads further back.
