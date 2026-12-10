---
name: appearance
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: The Traveller's seat, such as s2.
    text:
      type: string
      description: How play has changed their look, all of it in a few words, such as "left sleeve torn off, bandaged forearm". Empty clears it.
  required:
  - seat
  - text
---
Mark how play has changed a Traveller's appearance (a torn shirt, a bandage, soot, a borrowed
uniform), on top of how their player describes them. Everyone at the table sees it, and it
stays with the Traveller after the game. Give the whole current mark each time, since it
replaces the last; clear it when it no longer shows.
