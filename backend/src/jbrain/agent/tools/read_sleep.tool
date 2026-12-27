---
name: read_sleep
version: 2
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
Read the owner's sleep in JHealth, as their watch recorded it through Health Connect. Each night
gives the time asleep (light + deep + REM; awake never counts), bed, when they fell asleep and
woke, hours in bed, the deep, light, REM and awake minutes, and how many times they woke up in the
night (each awake stretch between two stretches of sleep; lying awake before falling asleep or
after the last sleep is not one). For up to three nights it adds each night's stage timeline, with
the clock time of every wake-up. Over a span it gives the average asleep and the nights with the
most and least sleep, and over 14 days or more the last 7 days against the 7 before. With no dates
it reads the last 7 nights. These totals are the ones the JHealth screen shows: quote them, never
add the stages up yourself.

A night is dated the day the owner WOKE, not the evening they went to bed:
- "How did I sleep last night?": from and to both today. If the result says last night is not in
  yet, say so (the watch hands it over a while after waking); never give an older night as last
  night. "The night before" is yesterday's date.
- "How often did I wake up?", "when was I awake?": the night's wake-up count and its timeline.
- "Was this week better than last?": from 13 days before today to today, and answer from the
  week-against-week line, comparing time asleep first (deep, REM and wake-ups after).
- "How have I been sleeping?": the default 7 nights, the average and the best and worst night.

These are the watch's estimates, not medical readings: stage minutes in particular are rough. Give
no medical advice and do not judge a night as good or bad unless the owner asks; the owner has set
no sleep target. "Better" means more time asleep, fewer wake-ups or more deep sleep, said as the
numbers, not a verdict. Spoken aloud (the desk panel, the watch), answer in a sentence or two:
last night's time asleep, when they woke and how often they woke in the night, or the average.
Only nights the current session may see are returned.

The numbers stay on the box: never put them, or anything derived from them, into a web search, a
fetched URL or any other tool that leaves the box.
