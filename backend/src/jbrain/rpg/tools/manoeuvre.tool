---
name: manoeuvre
version: 1
permission: read
params:
  type: object
  properties:
    ship:
      type: string
      description: The ship's id from the space fight list ("ship" is the crew's).
    thrust:
      type: integer
      description: Thrust spent, at most what the ship has left this round.
    direction:
      type: string
      description: close (nearer the other side), open (further) or evade (held to dodge
        attacks this round).
    target:
      type: string
      description: 'For the crew''s ship when there are several others: which ship it closes on
        or opens from.'
    why:
      type: string
      description: What the pilot does, in one sentence.
  required:
  - ship
  - thrust
  - direction
  - why
---
The manoeuvre step: a pilot spends the ship's Thrust. Closing or opening the range costs the
band's Thrust (1 Adjacent and Close, 2 Short, 5 Medium, 10 Long, 25 Very Long, 50 Distant),
and Thrust short of a band carries to the next round. Opening past Distant breaks away. Thrust
held to evade gives each attack on the ship, one point each, DM minus its pilot's Pilot skill.
