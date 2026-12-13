---
name: start_space_combat
version: 6
permission: read
params:
  type: object
  properties:
    ships:
      type: array
      description: 'Every ship the crew faces, each {name, range, hull, thrust, armour,
        sensors, weapons, pilot, gunner, sensor_op, engineer}. range is its band from the
        crew''s ship: adjacent, close, short, medium, long, very long or distant. hull,
        thrust and armour from the rules or the adventure. weapons are each {name, damage,
        range, mount, dm, count}: damage dice such as "2D", the longest band it reaches ("any" for a
        missile), mount turret (default), barbette, bay, screen or fixed, count 2 or 3 for a double
        or triple turret of that one weapon (one entry, fired as one), and dm only for a weapon
        whose own attack DM is not a beam laser''s +4 or a pulse laser''s +2. pilot is its pilot''s Pilot
        skill (0 to 6); gunner, sensor_op and engineer are those crew''s check DMs (skill plus
        characteristic DM); tactics, optional, is its commander''s Tactics (naval) check DM, rolled
        for its initiative. jump 0 for a ship with no jump drive. surprised true for a ship the crew
        caught unawares: it does nothing in round 1. sensors is basic, civilian, military, improved or advanced. tl, when
        known, is its tech level, which a Smart missile is measured against. power, when known, is
        its power plant''s output, which then must feed its systems, weapons and Thrust.'
      items:
        type: object
        properties:
          name:
            type: string
          range:
            type: string
          hull:
            type: integer
          thrust:
            type: integer
          armour:
            type: integer
          sensors:
            type: string
          tl:
            type: integer
          power:
            type: integer
          weapons:
            type: array
            items:
              type: object
              properties:
                name:
                  type: string
                damage:
                  type: string
                range:
                  type: string
                mount:
                  type: string
                dm:
                  type: integer
                count:
                  type: integer
              required:
              - name
              - damage
              - range
          pilot:
            type: integer
          gunner:
            type: integer
          sensor_op:
            type: integer
          engineer:
            type: integer
          tactics:
            type: integer
          jump:
            type: integer
          surprised:
            type: boolean
        required:
        - name
        - range
        - hull
    why:
      type: string
      description: What starts the fight, in one sentence.
    stations:
      type: object
      description: 'Optional: where each Traveller stands, {seat: station}, as the players
        said: captain, pilot, gunner, engineer or sensors; a gunner may name a weapon,
        "gunner: pulse laser". Left out, each takes the station their best skill suits.'
      additionalProperties:
        type: string
    our_ship:
      type: object
      description: 'Only if the crew''s ship sheet lacks them: its {hull, thrust, armour,
        sensors, weapons, power} from the rules. Kept for the rest of the game. tl, its tech level,
        for this fight only; surprised true when the crew is caught unawares (no actions in round
        1).'
  required:
  - ships
  - why
---
Start a space fight between the crew's ship and others. The engine rolls each ship's
initiative (2D plus its pilot's Pilot skill and its Thrust, plus its commander's Tactics
(naval) Effect: the crew captain's, or yours from tactics) and keeps range, hull, armor, Thrust, weapons and critical hits. Each round,
in initiative order: the maneuver step (`manoeuvre`: Thrust to close, open or hold to evade),
then the attack step (ship_attack, each weapon once; missiles fly as salvos, salvo_impact when
one strikes), then the actions step (ship_action: sensor lock, electronic warfare, jury-rig
repairs, reloading, boarding at Adjacent range). Each Traveller acts only from their own
station; ship_action reassign moves one, from the next round. There is one pilot and one
captain. space_round starts the next round; end_space_combat ends it.
