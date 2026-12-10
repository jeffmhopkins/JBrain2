---
name: pass_time
version: 1
permission: read
params:
  type: object
  properties:
    amount:
      type: integer
      description: How many units pass.
    unit:
      type: string
      description: rounds, seconds, minutes, hours, days or weeks.
    why:
      type: string
      description: What fills the time, in a few words.
  required:
  - amount
  - unit
  - why
---
Move the game's clock on when time passes in the story: a task's timeframe, a journey, a jump
(about a week), a rest.
