---
name: news_briefing
version: 1
permission: web
cost_class: expensive
side_effecting: true
params:
  type: object
  properties:
    preset:
      type: string
      description: >-
        Optional. Which briefing to write; omit for `daily_news`, the only one today.
    variables:
      type: object
      description: >-
        Optional. Values for the briefing's own `{{variables}}`. `daily_news` takes none: the
        date and time are filled in for you.
  required: []
---
Write the owner's spoken daily news briefing for the morning commute and save it to the research
library: top national, economy and world news, heavy space-industry and AI coverage (notable
SpaceX / Tesla / Elon Musk news whenever there is some), then local Space Coast news for Port St.
John and Titusville. About ten minutes read aloud, no sports or entertainment. Each day is its
own report, and briefings expire after 7 days.

Reach for it whenever the owner wants the news brief, the morning briefing, or "what's the news
today". One call does the whole run (gather the day's articles, read them, write); it does not
need a plan. The finished briefing is already shown to the owner as a card, so reply with one
line, not a restatement.
