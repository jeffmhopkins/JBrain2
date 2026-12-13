---
name: ship_attack
version: 4
permission: read
params:
  type: object
  properties:
    ship:
      type: string
      description: The firing ship's id ("ship" is the crew's).
    weapon:
      type: string
      description: The weapon's name, from the fight list.
    target:
      type: string
      description: The target ship's id.
    why:
      type: string
      description: One sentence the players see, such as "Ines fires the pulse laser."
    gunner:
      type: string
      description: 'For the crew''s ship, optional: the seat firing, if not the one at that
        gun.'
    dms:
      type: array
      description: Optional, up to four more DMs, each {source, value}.
      items:
        type: object
        properties:
          source:
            type: string
          value:
            type: integer
        required:
        - source
        - value
  required:
  - ship
  - weapon
  - target
  - why
---
The attack step: one weapon fires, once a round. A Gunner check, Average (8+), with the
range DM (+1 Short, -2 Long, -4 Very Long, -6 Distant), the weapon's own (+4 a beam laser, +2 a
pulse laser), a boon on a target the ship's sensors hold locked, and minus the target pilot's
skill if it holds Thrust to evade; a ship of 100 tons or more takes DM-6 at Close or Adjacent.
A hit deals the weapon's dice plus the Effect, less armor, to the hull, a double or triple
turret adding +1 a damage die for each weapon past the first; Effect 6+ is a critical hit, and
every 10% of the hull (rounded up) lost is another. A multi-rack missile turret launches a
missile from each rack. The engine does all of it; a crew gunner who picks their own
dice is asked to roll, which ends your turn. A missile rack launches instead, with no roll:
each missile one ship launches at one target in a round joins one salvo, which strikes in this
step at Medium or nearer (then salvo_impact), after 1 round at Long, 4 at Very Long, 10 at
Distant. A sandcaster only defends (ship_action disperse_sand).
