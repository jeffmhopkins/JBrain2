---
name: navigate
version: 1
permission: web
params:
  type: object
  properties:
    to:
      type: string
      description: Where to go, in the owner's words. A street address ("6 Elm Street"), a business or landmark ("Publix", "Kennedy Space Center"), or a kind ("pharmacy", "gas station", "coffee"). Never coordinates.
    travel_mode:
      type: string
      enum: [driving, walking, bicycling, transit]
      description: How they're getting there (default driving).
    show:
      type: boolean
      description: Default true posts the navigation card, which opens Google Maps on the owner's phone. False only looks the place up and returns its address and a directions link to you.
  required: [to]
---
Start Google Maps turn-by-turn navigation to a place, in one step: "navigate to 6 Elm
Street", "take me to the nearest pharmacy", "directions to Publix". It picks the match
nearest the owner by itself: an address that exists in several towns goes to the closest
one, a kind or a chain to its closest location. Never ask which one, and never ask the
owner to confirm first; the card names where it's going, so they can say if it's wrong.
In the owner's Android app the card opens Google Maps by itself; elsewhere it has a Start
button. Reply with one short line naming the place. Use it instead of web_search or
nearby_places whenever the owner wants to go somewhere. Only the destination's words and a
coarse, grid-snapped search area leave the box, never the owner's position.
