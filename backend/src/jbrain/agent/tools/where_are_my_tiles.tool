---
name: where_are_my_tiles
version: 1
permission: read
domains: [location]
params:
  type: object
  properties:
    tile:
      type: string
      description: One Tile's name, or part of it (e.g. "keys"). Omit for every linked Tile.
---
Where the owner's own Tile Bluetooth trackers (the small key, wallet and bag finders from
the Tile app, not map tiles) were last heard, and when. The box and the owner's phone
listen for them over Bluetooth. For each linked Tile it returns its name, the saved place
or nearest named spot where it was last heard, which listener heard it (the box or the
phone), how long ago, and whether it is in range right now. Call it for "where are my
keys", "where's my wallet tile", "when did my phone last hear my bag". OWNER-ONLY: it
reads the owner's location domain, so a chat without location is refused. Names and
times only, never a coordinate; nothing is shown in the chat.
