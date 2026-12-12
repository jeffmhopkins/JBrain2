---
name: travel
version: 1
permission: read
params:
  type: object
  properties:
    distance:
      type: number
      description: How far the ship goes.
    unit:
      type: string
      enum: [km, AU, diameters]
      description: >-
        km, AU, or diameters of a world (100 diameters is its jump limit); diameters need size
        or diameter_km.
    size:
      type: string
      description: For diameters. The world's UWP size digit, 1 to 9 or A.
    diameter_km:
      type: integer
      description: For diameters of a body with no size digit, such as a gas giant.
    thrust:
      type: integer
      description: Optional. G of thrust used; the ship's full thrust if left out.
    where:
      type: string
      description: Where the ship is when the burn ends, such as "At Regina's 100-diameter limit".
    why:
      type: string
      description: What the trip is for, in a few words.
  required:
  - distance
  - unit
  - where
  - why
---
Travel within a system under the ship's thrust: the engine works out the time (accelerate to
the midpoint, turn over, brake), runs the clock on by it and moves the ship. Use it for a run
out to the 100-diameter limit before a jump, from breakout to a world, or between worlds.
