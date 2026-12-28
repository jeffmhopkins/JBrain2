---
name: read_heart_rate
version: 3
permission: read
params:
  type: object
  properties:
    show:
      type: boolean
      description: Default true posts the chart; false returns only the numbers to you.
    from:
      type: string
      description: ISO date (YYYY-MM-DD), the first day to read, on the owner's clock. Optional; defaults to 13 days before `to`.
    to:
      type: string
      description: ISO date (YYYY-MM-DD), the last day to read. Optional; defaults to today.
    to_pad:
      type: string
      description: A pad file name ending .csv, e.g. "heart.csv". Writes every row there as CSV instead of answering with them, and returns only the file's columns and row count, for run_python (pad true) to analyze with pandas. Posts no chart.
    minutes:
      type: boolean
      description: With to_pad, writes every one-minute average the watch recorded (columns time, bpm, local time) instead of one row per day; at most the last 31 days of the span per file.
  required: []
---
Read the owner's heart rate, as their watch recorded it through Health Connect: each day's resting
heart rate and the day's lowest, average and highest readings, in beats per minute, with the span's
average resting rate. With no dates it reads the last 14 days. A day with no readings is left out.

These are the watch's readings, not medical measurements. Give no medical advice and do not
interpret a figure as healthy or unhealthy; if the owner is worried about their heart, say a doctor
is the one to ask. Spoken aloud (the desk panel, the watch), answer in a sentence: the resting rate
today or the average. Only days the current session may see are returned.

The numbers stay on the box: never put them, or anything derived from them, into a web search, a
fetched URL or any other tool that leaves the box.

For analysis (trends, correlations, statistics, anything past a glance), pass `to_pad` and work on
the file in run_python with `pad: true`; don't copy numbers out of an answer by hand. run_python's
sandbox has no network, so the file stays on the box.
