---
name: ship
version: 2
permission: read
params:
  type: object
  properties:
    fuel:
      type: integer
      description: Tons of fuel to add or take away (a burn, a leak), signed; added fuel costs nothing, so fuel bought or skimmed goes through upkeep refuel (refined Cr500/t, unrefined Cr100/t).
    hull:
      type: integer
      description: Hull points to take away (damage) or add back (repairs), signed.
    account:
      type: integer
      description: Credits into (+) or out of (-) the ship's own account, signed.
    where:
      type: string
      description: Where the ship is now, such as "Docked at the highport" or "In jump".
    repair:
      type: string
      description: 'A critical hit mended in a yard or by the crew''s own long work: its
        location, such as m-drive, or "all".'
    why:
      type: string
      description: What happened, in a few words.
  required:
  - why
---
Change the crew's ship: its fuel, its hull, its account (the ship's money, not a Traveller's
own) or where it is, or mend its critical hits. Give only what changes. The ship sheet the
players see is these numbers.
