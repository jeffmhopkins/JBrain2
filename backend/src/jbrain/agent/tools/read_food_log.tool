---
name: read_food_log
version: 8
permission: read
params:
  type: object
  properties:
    show:
      type: boolean
      description: Show the owner the calories-by-day chart (default false, which returns only the numbers to you). Set true only when they ask to see a chart.
    from:
      type: string
      description: ISO date (YYYY-MM-DD), the first day to read, on the owner's clock. Optional; defaults to six days before `to`.
    to:
      type: string
      description: ISO date (YYYY-MM-DD), the last day to read. Optional; defaults to today.
    to_pad:
      type: string
      description: A pad file name ending .csv, e.g. "food.csv". Writes every row there as CSV instead of answering with them, and returns only the file's columns and row count, for run_python (pad true) to analyze with pandas. Posts no chart.
    items:
      type: boolean
      description: With to_pad, writes one row per food in each meal instead of one per day (columns time, meal, status, item, grams, kcal, protein_g, carbs_g, fat_g, local time). Only status ready counts in a day's totals.
  required: []
---
Read the owner's food log in JHealth, their tracker app (it was called "Food & weight"; "food and
weight", "my tracker" and "JHealth" all mean these logs, read with this tool and read_weight,
read_sleep and read_heart_rate): each day's calories, protein, carbs and fat, and the meals behind them
with their items (name, grams, calories) and the owner's note when they typed one. With no dates it
reads the last 7 days. A day may also carry "burned N kcal": the total calories the owner's watch
says they burned that day (Health Connect, resting energy included), not an estimate from food.
Today's burned figure is a running total that grows through the day. Report eaten and burned side by
side when asked; do not call their difference a deficit or surplus the owner should act on.

The numbers are ESTIMATES from a photo and a note, made by the box's vision model. One meal's
estimate is rough (often off by a quarter or more); a week's total is much closer, so prefer daily
and weekly sums over any single plate when you talk about how much the owner eats. A line marked
"owner" or "usual" carries the owner's own correction or a food they weighed once, and is more
reliable than the model's guess. A meal still being estimated, or whose estimate failed, has no
numbers yet: say so rather than counting it as zero.

The owner has set no calorie, protein or weight target. Do not assume one, judge a day as good or
bad, or suggest a diet unless the owner asks or states a target of their own. Report what the log
holds. Only meals the current session may see are returned; it returns nothing when none are in
scope.

These are the owner's personal statistics, not medical readings: give no medical advice. Spoken
aloud (the desk panel, the watch), answer in a sentence or two with the day's total or the average,
not the list of meals. The numbers stay on the box: never put them, or anything derived from them,
into a web search, a fetched URL or any other tool that leaves the box.

For analysis (trends, correlations, statistics, anything past a glance), pass `to_pad` and work on
the file in run_python with `pad: true`; don't copy numbers out of an answer by hand. run_python's
sandbox has no network, so the file stays on the box.
