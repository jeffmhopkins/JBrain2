---
name: heal
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: The Traveller being treated (the patient).
    method:
      type: string
      description: 'first aid: a medic treats wounds soon after they are taken (the medic''s
        Medic check, rolled now; its Effect is the points restored), once per injury until
        new damage. surgery: for a patient
        with STR, DEX and END all hurt (the same check; a failure costs the patient points).
        medical care: days in a sickbay or hospital under a doctor. rest: days of full rest
        with no care. stun: an hour''s rest clears stun damage. wake: an unconscious Traveller
        tries to come round, once a minute.'
    why:
      type: string
      description: What the treatment is and where, one sentence the players see.
    medic:
      type: string
      description: 'first aid and surgery: the crew seat making the Medic check. Their own
        player rolls it.'
    days:
      type: integer
      description: 'medical care and rest: how many days, 1 to 30. Stops early once healed. The
        clock moves on by the days used.'
    doctor:
      type: string
      description: 'medical care: a crew seat acting as doctor.'
    doctor_medic:
      type: integer
      description: 'medical care by someone outside the crew (a ship''s doctor, a hospital):
        their Medic level, -3 for none.'
    favour:
      type: array
      items:
        type: string
      description: 'first aid and surgery, optional: the characteristics (STR, DEX, END) the
        patient wants healed first, in order. Unnamed, points are shared evenly.'
    dms:
      type: array
      description: 'first aid and surgery, optional: up to four DMs on the Medic check, each
        {source, value}: a medikit, no kit at all, working under fire.'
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
    boon:
      type: boolean
    bane:
      type: boolean
  required:
  - seat
  - method
  - why
---
Treat a Traveller by the book. The engine rolls or asks for every die, decides the points and
moves the clock; you never set a number of points. First aid and surgery end your turn while
the medic rolls.
