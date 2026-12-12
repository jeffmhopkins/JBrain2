---
name: opposed_check
version: 2
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: The Traveller making the first check.
    skill:
      type: string
      description: Their skill, with speciality if any, or "none".
    characteristic:
      type: string
      description: The characteristic that goes with it, such as DEX.
    opponent:
      type: string
      description: A crew seat, or the name of the person on the other side.
    opponent_skill:
      type: string
      description: 'A crew opponent: their skill, or "none".'
    opponent_characteristic:
      type: string
      description: 'A crew opponent: their characteristic.'
    opponent_dm:
      type: integer
      description: 'Anyone else: their skill level plus characteristic DM, -6 to 10.'
    why:
      type: string
      description: What the contest is, one sentence the players see.
    dms:
      type: array
      description: 'Optional: up to four DMs the rules list for the first check, each {source,
        value}, such as optical aids helping a Recon check against Stealth (+1 to +3).'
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
      description: 'Optional: the first side has help (good tools, an aid, circumstances in
        their favor).'
    bane:
      type: boolean
      description: 'Optional: the first side is hindered (poor tools, dim light, circumstances
        against them).'
    opponent_dms:
      type: array
      description: 'Optional: up to four DMs the rules list for the opponent''s check, such as
        camouflage helping their Stealth (+1 to +3). For a crew opponent these are on top of
        their own skill and characteristic.'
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
    opponent_boon:
      type: boolean
      description: 'Optional: the opponent has help.'
    opponent_bane:
      type: boolean
      description: 'Optional: the opponent is hindered.'
  required:
  - seat
  - skill
  - characteristic
  - opponent
  - why
---
Two sides against each other: sneaking past a guard (Stealth against their Recon), a lie
against a sharp listener, an arm wrestle. Both roll an Average check; the higher Effect wins and
a tie is yours to settle. A crew opponent rolls their own check after the first. Each side's
check is a normal one: give each its own DMs, boon or bane.
