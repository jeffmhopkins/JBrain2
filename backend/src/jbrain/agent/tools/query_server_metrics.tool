---
name: query_server_metrics
version: 4
permission: read
params:
  type: object
  properties:
    range:
      type: string
      enum: ["6h", "24h", "2d", "7d", "30d", "90d", "1y"]
      description: How far back to summarize (default 24h).
    show:
      type: boolean
      description: Show the owner the metrics card (sparklines for each metric). Default false, which returns only the numbers to you.
---
Summarize the server's own hardware health over a recent time window — CPU load,
memory and disk usage, GPU utilization, fan speed, and swap — from the recorded
host telemetry. Use it to answer questions about how the machine itself has been
behaving (e.g. "has it been running hot, throttling, or low on memory lately?").

This is host hardware telemetry sampled every 5 seconds, NOT the owner's notes —
do not use it to answer questions about the owner's knowledge base. Ranges past two
days are summarized from one-minute rollups, and past thirty days from hourly ones;
each keeps its bucket's peak, so a short spike is still reflected.

**Query or show.** By default this only returns the numbers to you: use them to answer, and
quote the ones that matter. Pass `show: true` when the owner wants to SEE the graphs ("show
me the server metrics", "graph the load this week"); the card then shows each metric's
current, peak and average, so do NOT read the numbers back line by line; give a one-line
takeaway (is it healthy, running hot, throttling, low on memory?).
