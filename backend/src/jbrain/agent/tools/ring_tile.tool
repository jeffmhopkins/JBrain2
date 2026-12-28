---
name: ring_tile
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    tile:
      type: string
      description: The Tile's name, or part of it (e.g. "keys"). Must pick out one linked Tile.
    volume:
      type: string
      enum: [low, medium, high]
      description: How loud. Default high.
  required: [tile]
---
Make one of the owner's Tile Bluetooth trackers (on keys, a wallet, a bag) play its song,
so the owner can find it by ear. The box's own Bluetooth rings it, so the Tile has to be
within range of the box, roughly inside the house; out of range, it says so and the owner
can ring it from the Tile app instead. Takes about 20 seconds and rings for about 8. Call
it for "ring my keys", "make my wallet beep", "help me find my bag". Owner only. Nothing is
shown in the chat.
