---
name: call_for_check
version: 3
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: 'The Traveller''s seat: s1, s2, s3 or s4.'
    skill:
      type: string
      description: 'The skill the task uses, as the rules name it, with a specialty where it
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
      description: 'Optional, up to four extra DMs the rules list for this task, each {source,
        value}, such as {"source": "high winds", "value": -1} or {"source": "scope", "value":
        1}. Only DMs the rulebook names: good or poor tools, light and other circumstances are
        a boon or bane instead. Never repeat the skill or characteristic DM.'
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
      description: 'Optional: they have help, such as good tools, competent aids or other
        circumstances in their favor (roll three dice, keep the best two). Only one boon
        counts, however many apply.'
    bane:
      type: boolean
      description: 'Optional: they are hindered, such as by poor tools, dim light or other
        circumstances against them (roll three, keep the worst two). A boon and a bane
        cancel.'
    also_doing:
      type: integer
      description: 'Optional: how many other things the Traveller is doing at the same time,
        such as flying while firing the ship''s guns. Each makes this check one difficulty
        step harder; call each task''s check with the same count.'
    timeframe:
      type: string
      enum:
      - 1D seconds
      - 1D combat rounds
      - 1D x 10 seconds
      - 1D minutes
      - 1D x 10 minutes
      - 1D hours
      - 1D x 4 hours
      - 1D x 10 hours
      - 1D days
      description: 'Optional: how long the task normally takes, such as 1D minutes for first
        aid or a basic technical task, 1D hours to research a problem, 1D x 10 hours to repair
        a damaged ship. Given, the engine rolls the time it took and moves the clock.'
    haste:
      type: integer
      description: 'Optional, with timeframe: the player''s choice, made before the roll, to
        work faster (+1 a step up the timeframe ladder, DM-2 each) or take more care (-1 a step
        down, DM+2 each). Ask the player before calling; never choose it for them.'
    chain:
      type: boolean
      description: 'Optional: this check is the next step after the last one rolled in this
        scene, so that one''s Effect carries in as a DM (Effect -6 or worse -3, -5 to -2 -2,
        -1 -1, 0 none, 1 to 5 +1, 6 or more +2). Use it for a task of several steps, and for a
        crewmate helping: roll the helper''s check first, then the main one with chain.'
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
