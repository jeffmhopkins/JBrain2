---
name: heal
version: 2
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: The Traveller being treated (the patient).
    method:
      type: string
      description: 'first aid: a medic starts within one minute of the injury (the medic''s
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
      description: 'first aid and surgery, optional: up to four other DMs the rules list for
        the Medic check, each {source, value}. Not the medikit or an implant: give medikit_tl or
        implant_tl and the engine adds those. Circumstances such as working under fire or
        poor light are a bane.'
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
      description: 'Optional: the medic has help, such as a competent aid or good conditions.'
    bane:
      type: boolean
      description: 'Optional: the medic is hindered, such as working under fire or in the dark.'
    medikit_tl:
      type: integer
      description: 'first aid, optional: the Tech Level of the medikit the medic uses. The
        engine adds the book''s DM (none below TL10).'
    facility_tl:
      type: integer
      description: 'surgery and medical care, optional: the Tech Level of the sickbay or
        hospital. Needed with implant_tl or billed.'
    implant_tl:
      type: integer
      description: 'surgery, optional: the Tech Level of the patient''s highest relevant augment
        (cybernetic or genetic). If it is ahead of facility_tl the surgeon''s check takes DM- the
        difference.'
    billed:
      type: boolean
      description: 'surgery and medical care, optional: a hospital that charges (not the crew''s
        own sickbay). The engine takes the book''s fee from the patient''s credits (surgery
        1D x Cr50 x TL; care about Cr100 a month per TL) and says what is still owed.'
  required:
  - seat
  - method
  - why
---
Treat a Traveller by the book. The engine rolls or asks for every die, decides the points and
moves the clock; you never set a number of points. First aid and surgery end your turn while
the medic rolls.
