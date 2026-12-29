---
name: bot_follow
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    player:
      type: string
      description: The online player's gamertag.
  required: [player]
---
Stay within a few blocks of an online player as they move, until you stop it, they
leave, or 5 minutes pass.
