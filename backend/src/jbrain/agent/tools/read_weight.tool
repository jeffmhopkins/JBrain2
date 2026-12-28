---
name: read_weight
version: 4
permission: read
params:
  type: object
  properties:
    show:
      type: boolean
      description: Default true posts the chart; false returns only the numbers to you.
    from:
      type: string
      description: ISO date (YYYY-MM-DD), the first day to read, on the owner's clock. Optional; defaults to 29 days before `to`.
    to:
      type: string
      description: ISO date (YYYY-MM-DD), the last day to read. Optional; defaults to today.
    to_pad:
      type: string
      description: A pad file name ending .csv, e.g. "weight.csv". Writes every row there as CSV instead of answering with them, and returns only the file's columns and row count, for run_python (pad true) to analyze with pandas. Posts no chart.
  required: []
---
Read the owner's weigh-ins: each one with its time and value, the 7-day average, and how both moved
over the period. With no dates it reads the last 30 days. Values are in the unit of the owner's
newest weigh-in (lb or kg); older entries in the other unit are converted.

Day-to-day weight swings by a pound or two with water and food, so the 7-day average is the number
to describe a trend with, not two single weigh-ins. The owner has set no target weight: do not
assume one, call a change good or bad, or give weight-loss advice unless the owner asks or states a
goal of their own. Only weigh-ins the current session may see are returned; it returns nothing when
none are in scope.

These are the owner's personal statistics, not medical readings: give no medical advice. Spoken
aloud (the desk panel, the watch), answer in a sentence with the latest weigh-in or the 7-day
average and how it moved. The numbers stay on the box: never put them, or anything derived from
them, into a web search, a fetched URL or any other tool that leaves the box.

For analysis (trends, correlations, statistics, anything past a glance), pass `to_pad` and work on
the file in run_python with `pad: true`; don't copy numbers out of an answer by hand. run_python's
sandbox has no network, so the file stays on the box.
