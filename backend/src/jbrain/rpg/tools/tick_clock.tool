---
name: tick_clock
version: 1
permission: read
params:
  type: object
  properties:
    clock:
      type: string
      description: The clock's id (c1, c2, ...) or hull for the ship.
    ticks:
      type: integer
      description: How many segments to fill.
    why:
      type: string
      description: consequence (a threat closing in after a 1-5 roll) or progress (the crew's success
        moving their own goal on).
  required:
  - clock
  - ticks
  - why
---
Fill segments of a clock. A consequence tick spends the last roll's consequences; a progress
tick is capped by what the roll earned.
