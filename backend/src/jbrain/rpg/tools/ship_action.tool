---
name: ship_action
version: 1
permission: read
params:
  type: object
  properties:
    ship:
      type: string
      description: The ship's id ("ship" is the crew's).
    action:
      type: string
      description: sensor_lock (on target) or repair (jury-rig the damaged location).
    target:
      type: string
      description: For sensor_lock, the ship to lock on to.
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
The actions step. sensor_lock: Electronics (sensors), Average, with the sensors' grade DM; a
lock gives every attack on that ship a boon. repair: Mechanic, Average, at DM minus the damage's
Severity; it sets that critical's lasting effects aside until the fight ends.
