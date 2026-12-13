---
name: ship_action
version: 5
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
        break_lock, jam_comms, reload, board, dogfight, dock, overload_drive,
        overload_plant, leadership, aid_gunners, offline_system, online_system or reassign.'
    target:
      type: string
      description: 'sensor_lock, jam_comms, board, dogfight, dock: the other ship. break_lock: the ship
        holding the lock. point_defence, jam_missiles: the salvo id. reassign: the new station
        (captain, pilot, gunner, engineer, sensors or marine; "gunner: pulse laser"). disperse_sand,
        optional: the ship whose laser it meets, or a boarding id to sand the boarders as they
        cross.'
    weapon:
      type: string
      description: 'point_defence: the turret laser; disperse_sand: the sandcaster; reload:
        the missile rack or sandcaster. Optional when the ship has only one that fits.'
    thrust:
      type: integer
      description: 'dogfight only: the Thrust the crew''s ship puts into it (+1 each), whichever
        ship starts it.'
    systems:
      type: array
      description: 'offline_system, online_system: weapon names, or "non-essentials" (halves
        the basic systems'' draw).'
      items:
        type: string
    party:
      type: array
      description: 'board, optional: the crew''s seats who go across; without it the marines
        go.'
      items:
        type: string
    willing:
      type: boolean
      description: 'dock only: true when the other ship wants to be docked with.'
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
        station; they must hold that station. reassign: who changes duty.'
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
repair (the engineer): Engineer, Average, INT or EDU, at DM minus the damage's Severity and
DM+1 for each earlier round spent on that critical (a new hit there starts it over); it sets
that critical's effects aside (lost Thrust, a disabled or baned weapon, the sensor, computer
and pilot DMs, a disabled jump drive) for 1D hours, but not hull damage, lost armor or cargo,
or anything destroyed. Reactions: point_defence (a turret laser against a salvo
about to strike this ship, Gunner, Average, Effect = missiles downed; the laser can't fire this
round); disperse_sand (a sandcaster, before an enemy laser fires on the crew, Gunner, Average,
one canister: 1D + Effect armor against that shot; the engine puts up sand for your ships by
itself); jam_missiles (Electronics (sensors), Difficult, Effect = missiles from one salvo aimed
at this ship, or at one of its side within Close range, sent astray, once a round each salvo). break_lock and jam_comms are opposed
Electronics (sensors) and (comms) against the other ship's operator. reload refills a missile
rack (12) or sandcaster (20); it makes no attack that round. board sends boarders across at
Adjacent range; the engine settles it after 2D rounds.
Close in: dogfight (within Close, at the start of a round before attacks): opposed Pilot
checks with tonnage DMs and the Thrust put in (the crew's from thrust, your ship's all it has
left); the winner gets DM+2 on all its attacks this round and the loser DM-2, and a draw keeps
fixed mounts off. A ship of 100 tons or more takes DM-6 on every attack at Close or Adjacent,
dogfight called or not. dock (a point
of Thrust at Adjacent): a Pilot check, or opposed with a bane on the docker when the other is
unwilling; docked ships can board. The engineer: overload_drive (Thrust +1 next round) or
overload_plant (+10% power next round, yours to rule on), Engineer, Difficult, DM-2 for each
time before, a Severity 1 critical on Effect -6 or worse. The captain: leadership, whose
Effect, even negative, is added to the ship's initiative next round. reassign: a Traveller
changes duty instead of acting, doing nothing else this round, at the new station from the
next. A double or triple laser turret adds DM+1 or +2 to point defense; linked sandcasters add
+1 armor each past the first.
Power, for a ship with a power figure: basic systems first, then the weapons online, then
Thrust; a power plant critical cuts it, and a weapon the plant can't feed won't fire.
offline_system / online_system (the engineer, Engineer (power), Average): the systems go off or
come back at the start of next round. aid_gunners (the pilot, a point of Thrust, once a
round): Pilot, the Effect a task chain DM on every attack this ship makes this round.
disperse_sand at a boarding id, from the boarded ship in the round the boarders launch: on a
hit each boarder takes 8D.
