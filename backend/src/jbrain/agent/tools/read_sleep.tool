---
name: read_sleep
version: 1
permission: read
params:
  type: object
  properties:
    from:
      type: string
      description: ISO date (YYYY-MM-DD), the first night to read (the date the owner woke), on the owner's clock. Optional; defaults to six days before `to`.
    to:
      type: string
      description: ISO date (YYYY-MM-DD), the last night to read. Optional; defaults to today.
  required: []
---
Read the owner's sleep, as their watch recorded it through Health Connect: each night with the time
asleep, when they went to bed and woke, time awake in between, and the light, deep and REM minutes
when the watch tracks stages, plus the average asleep over the span. With no dates it reads the last
7 nights. A night is dated the day the owner woke; a nap counts on the day it ends, so a day can hold
more than one session.

These are the watch's estimates, not medical readings: stage minutes in particular are rough. Give
no medical advice and do not judge a night as good or bad unless the owner asks; the owner has set
no sleep target. Spoken aloud (the desk panel, the watch), answer in a sentence: last night's time
asleep and when they woke, or the average. Only nights the current session may see are returned.

The numbers stay on the box: never put them, or anything derived from them, into a web search, a
fetched URL or any other tool that leaves the box.
