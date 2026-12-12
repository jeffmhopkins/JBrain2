---
name: opposed_check
version: 1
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
      description: 'Optional: up to four DMs on the first check, each {source, value}.'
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
  - seat
  - skill
  - characteristic
  - opponent
  - why
---
Two sides against each other: sneaking past a guard (Stealth against their Recon), a lie
against a sharp listener, an arm wrestle. Both roll an Average check; the higher Effect wins and
a tie is yours to settle. A crew opponent rolls their own check after the first.
