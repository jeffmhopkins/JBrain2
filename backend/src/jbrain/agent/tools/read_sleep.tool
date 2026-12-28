---
name: read_sleep
version: 6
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
    card:
      type: string
      enum: [night, wakeups, nights, trend, compare]
      description: A card to show in the chat with the answer. Optional; leave it out to read the data only, which suits most questions and any turn that uses the numbers for something else.
    to_pad:
      type: string
      description: A pad file name ending .csv, e.g. "sleep.csv". Writes every row there as CSV instead of answering with them, and returns only the file's columns and row count, for run_python (pad true) to analyze with pandas. Posts no chart.
    stages:
      type: boolean
      description: With to_pad, writes every sleep stage instead of one row per night (columns night, start, end, minutes, stage; stage is light, deep, rem, awake, sleeping or another the watch names), local time.
  required: []
---
Read the owner's sleep in JHealth, as their watch recorded it through Health Connect. Each night
gives the time asleep (light + deep + REM; awake never counts), bed, when they fell asleep and
woke, hours in bed, the deep, light, REM and awake minutes, and how many times they woke up in the
night (each awake stretch between two stretches of sleep; lying awake before falling asleep or
after the last sleep is not one). For up to three nights it adds each night's stage timeline and
every wake-up's clock start and end. Over a span it gives the average asleep, the nights with the
most and least sleep, how the newest night compares with the others' average (quote that line
rather than comparing yourself), and over 14 days or more the last 7 days against the 7 before.
With no dates it reads the last 7 nights. These totals are the ones the JHealth screen shows:
quote them, never add the stages up yourself.

A night is dated the day the owner WOKE, not the evening they went to bed:
- "How did I sleep last night?": from and to both today. If the result says last night is not in
  yet, say so (the watch hands it over a while after waking); never give an older night as last
  night. "The night before" is yesterday's date.
- "How often did I wake up?", "when was I awake?", "when was I waking up most?": that night's
  wake-ups line, which gives each one's clock times. Read the night again with from and to on its
  date if an earlier result spanned more than three nights and so had no timeline.
- "Was this week better than last?": from 13 days before today to today, and answer from the
  week-against-week line, comparing time asleep first (deep, REM and wake-ups after).
- "How have I been sleeping?": the default 7 nights, the average and the best and worst night.

Answer in words first. Add a card when seeing it helps more than a sentence, or the owner asks to
see it, and pick the one made for the question:
- night: the newest night's stage bar, bed to wake, the stage minutes and how it compares with the
  other nights read. "How did I sleep last night?" when the owner wants to see it.
- wakeups: the newest night's wake-ups lit on its timeline, close ones grouped, with their times.
  "When was I waking up?"
- nights: a row per night from bed to wake on one clock, in stages. For bedtimes, wake times and
  how the nights were shaped. Two nights or more.
- trend: the nightly time asleep as a line. For whether sleep is going up or down over a span.
  Two nights or more.
- compare: the last 7 days against the 7 before. Read from 13 days before the last night.
If the card can't be drawn the result says why after the data; answer from the data regardless.

These are the watch's estimates, not medical readings: stage minutes in particular are rough. Give
no medical advice and do not judge a night as good or bad unless the owner asks; the owner has set
no sleep target. "Better" means more time asleep, fewer wake-ups or more deep sleep, said as the
numbers, not a verdict. Spoken aloud (the desk panel, the watch), answer in a sentence or two:
last night's time asleep, when they woke and how often they woke in the night, or the average.
Only nights the current session may see are returned.

The numbers stay on the box: never put them, or anything derived from them, into a web search, a
fetched URL or any other tool that leaves the box.

For analysis (trends, correlations, statistics, anything past a glance), pass `to_pad` and work on
the file in run_python with `pad: true`; don't copy numbers out of an answer by hand. run_python's
sandbox has no network, so the file stays on the box.
