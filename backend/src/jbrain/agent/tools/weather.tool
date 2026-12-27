---
name: weather
version: 6
permission: web
params:
  type: object
  properties:
    show:
      type: boolean
      description: Default true posts the forecast or storm card; false returns only the text to you.
    location:
      type: string
      description: The place, as a plain name — a city, "city, state", "city, country" or a landmark (e.g. "Cocoa, FL", "Nassau, Bahamas"). No ZIP codes, coordinates or street addresses. Omit it to use the owner's current location (resolved to the nearest city).
    when:
      type: string
      enum: [today, week, past, storm]
      description: What to look up. "today" (default) is conditions now plus the next hours; "week" is a 7-day daily outlook; "past" is weather history over start_date..end_date; "storm" is the nearest active hurricane or tropical storm and any official watch or warning.
    start_date:
      type: string
      description: For "past" only. First day, YYYY-MM-DD, in the past.
    end_date:
      type: string
      description: For "past" only. Last day, YYYY-MM-DD, in the past and on or after start_date. One call covers up to a year; for several years, one call per year.
    detail:
      type: string
      enum: [summary, daily, hourly]
      description: For "past" only. "summary" (default) is one paragraph of aggregates; "daily" one row per day (up to ~92 days); "hourly" the hour-by-hour heat index (up to 7 days).
  required: []
---
Weather for a place: the forecast, the past, or an active tropical storm. One call, no
scraping, so prefer it over web_search for any of these. Omit `location` to use where the
owner is now (it sends only the nearest city, never their exact position). If a place
can't be found, retrying it in another comma format won't help; try the nearest larger
city.

- **today / week**: the owner sees a weather card with every number, hour or day, the NWS
  heat index (with the day's peak) and any official alert. Don't restate it. Reply with at
  most a one-line takeaway ("Rain most likely Wednesday."; "Heat Advisory, feels like 110°
  this afternoon."), or nothing. An alert in the summary is real NWS data, worth a line.
  It reaches a week ahead; for longer outlooks, search the web.
- **past**: aggregates for a date range (temperature, humidity, rain and snow, wind, sun,
  pressure) and the heat index, which is published nowhere and computed here from hourly
  data: the average, the average daily peak (what people usually mean), the hottest hour
  and days in the NWS "Danger" band. Use it for "how hot was last July" or trends across
  years; for "the last five Julys" make five calls, which run together.
- **storm**: the active hurricane, tropical storm or depression nearest the place (from the
  National Hurricane Center): category, winds, pressure, motion, distance and direction.
  The card shows the track and cone and, inside U.S. NWS coverage only, the official
  watch or warning, a wind and rain timeline and impacts. Don't restate it. Never claim
  a watch or warning the result does not name. Surge is a banded estimate and timing is
  approximate. Never tell the owner to evacuate; point to local emergency management and
  hurricanes.gov for official orders.

With `show: false` there is no card, so the text is all the owner has of it: say what
matters.
