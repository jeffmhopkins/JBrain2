---
name: shop
version: 2
permission: read
params:
  type: object
  properties:
    open:
      type: boolean
      description: true to open a shopping trip, false to close it.
    tl:
      type: integer
      description: When opening, the world's tech level (from its UWP); nothing above it is for sale.
    place:
      type: string
      description: When opening, where they shop (a starport's concourse, a market).
    why:
      type: string
      description: When opening, what they are shopping for, in a few words.
  required:
  - open
---
Open a shopping trip when the crew goes to buy gear: the players outfit their Travellers from
the rules' gear list, up to the tech level, on their own screens. Close it when they move on.
The shop does not know the world's Law Level: what the law there forbids is yours to rule in
the story (a seized weapon is a gear lose).
