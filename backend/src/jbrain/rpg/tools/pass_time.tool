---
name: pass_time
version: 2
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
(about a week), a rest. When about six hours pass, an encounter check is due (p86, more often
for long journeys or a crew drawing attention); each day in space, an encounter with
daily_check (p145).
