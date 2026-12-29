---
name: bot_go
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    x:
      type: number
      description: Where to walk, east-west. Give x and z (and y if you know it).
    y:
      type: number
      description: The height, if you know it. Leave it out and the body finds the ground.
    z:
      type: number
      description: Where to walk, north-south.
    player:
      type: string
      description: An online player's gamertag, to walk to where they stand now.
    place:
      type: string
      description: A player's saved place by name, like "home".
    by:
      type: string
      description: Whose saved place, when two players have one by that name.
---
Walk the bot somewhere: to coordinates (x and z, and y if you know it), to an online
player, or to a saved place. Give exactly one of the three. The body finds the path and
the ground itself, a hop at a time, and says when it arrived or where it got stuck.
