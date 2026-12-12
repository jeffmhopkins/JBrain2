---
name: ship_action
version: 2
permission: read
params:
  type: object
  properties:
    ship:
      type: string
      description: The ship's id ("ship" is the crew's).
    action:
      type: string
      description: 'sensor_lock, repair, point_defence, disperse_sand, jam_missiles,
        break_lock, jam_comms, reload or board.'
    target:
      type: string
      description: 'sensor_lock, jam_comms, board: the other ship. break_lock: the ship
        holding the lock. point_defence, jam_missiles: the salvo id. disperse_sand,
        optional: the ship whose laser it meets.'
    weapon:
      type: string
      description: 'point_defence: the turret laser; disperse_sand: the sandcaster; reload:
        the missile rack or sandcaster. Optional when the ship has only one that fits.'
    edges:
      type: object
      description: 'board only: what each side has over the other, {attacker: [...],
        defender: [...]}, from armour, weapons, tactics, numbers, vastly outnumbers; the
        defender may add "no marines".'
      properties:
        attacker:
          type: array
          items:
            type: string
        defender:
          type: array
          items:
            type: string
    location:
      type: string
      description: For repair, the damaged location, such as m-drive or sensors.
    seat:
      type: string
      description: 'For the crew''s ship, optional: who does it, if not the one at that
        station.'
    why:
      type: string
      description: One sentence the players see.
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
  - action
  - why
---
The actions step, and the gunners' and sensor operators' reactions. sensor_lock: Electronics
(sensors), Average, with the sensors' grade DM; a lock gives every attack on that ship a boon.
repair: Mechanic, Average, at DM minus the damage's Severity; it sets that critical's lasting
effects aside until the fight ends. Reactions: point_defence (a turret laser against a salvo
about to strike this ship, Gunner, Average, Effect = missiles downed; the laser can't fire this
round); disperse_sand (a sandcaster, before an enemy laser fires on the crew, Gunner, Average,
one canister: 1D + Effect armor against that shot; the engine puts up sand for your ships by
itself); jam_missiles (Electronics (sensors), Difficult, Effect = missiles from one salvo aimed
at this ship sent astray, once a round each salvo). break_lock and jam_comms are opposed
Electronics (sensors) and (comms) against the other ship's operator. reload refills a missile
rack (12) or sandcaster (20); it makes no attack that round. board sends boarders across at
Adjacent range; the engine settles it after 2D rounds.
