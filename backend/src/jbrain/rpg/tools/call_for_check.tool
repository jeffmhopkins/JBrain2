---
name: call_for_check
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: 'The Traveller''s seat: s1, s2, s3 or s4.'
    skill:
      type: string
      description: 'The skill the task uses, as the rules name it, with a speciality where it
        matters, such as "Electronics (sensors)" or "Pilot (small craft)". "none" for a plain
        characteristic check. The engine adds the Traveller''s level, or DM-3 untrained.'
    characteristic:
      type: string
      description: 'STR, DEX, END, INT, EDU or SOC: the one the task leans on. The engine adds
        its DM.'
    difficulty:
      type: string
      description: 'Simple (2+), Easy (4+), Routine (6+), Average (8+), Difficult (10+), Very
        Difficult (12+), Formidable (14+) or Impossible (16+). Average when in doubt.'
    why:
      type: string
      description: 'One sentence the player sees: what the check is for and what goes wrong
        if it fails, such as "Average: the lock is old, but a bad cut trips the alarm."'
    dms:
      type: array
      description: 'Optional, up to four extra DMs from the situation, each {source, value},
        such as {"source": "proper tools", "value": 1}. Never repeat the skill or
        characteristic DM.'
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
      description: 'Optional: the situation strongly favours them (roll three dice, keep the
        best two).'
    bane:
      type: boolean
      description: 'Optional: the situation strongly works against them (roll three, keep the
        worst two).'
  required:
  - seat
  - skill
  - characteristic
  - difficulty
  - why
---
Ask a Traveller for a check when what they try could fail and failing matters. The engine rolls
2D plus their DMs against the difficulty (or they pick their own dice); never invent dice. The
result, with its Effect, comes back to you: Effect 0 or more succeeds, and the bigger the
Effect the better (or worse) it goes. This ends your turn when a player rolls.
