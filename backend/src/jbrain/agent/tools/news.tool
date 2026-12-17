---
name: news
version: 1
permission: web
params:
  type: object
  properties:
    query:
      type: string
      description: Search the news for a story in plain terms (topic, people, place, optionally an outlet). Never put a calendar date in it; use `since`.
    category:
      type: string
      description: Instead of a query, pull a curated feed set for a topic — space, ai_tech, national, economy, world or local. An unknown one returns the list.
    since:
      type: string
      description: How recent — day (default), week, month or year.
    limit:
      type: integer
      description: Maximum results (default 6 for a query, 8 for a category; max 10).
  required: []
---
Recent news as dated article leads (title, date, outlet, URL, snippet). Pass a `query` to
search news engines for a story, or a `category` to pull hand-picked trusted feeds for a
topic (the better start for a daily-brief topic: no search throttling). Use it instead of
web_search for current events: it finds dated articles, not almanac pages.

A result is a LEAD, not a fact. A headline or snippet is an unverified preview and must
never be reported or cited on its own: web_fetch the URL, read the page and check its own
date against today. The one exception is a feed item marked "✓ full text", which carries
the article body: treat it as already opened and don't fetch it again.

Prefer freely fetchable outlets (AP, NPR, PBS, BBC, The Guardian) or the primary source.
Reuters, the WSJ and Bloomberg block this system's fetches, so find the same story on a
free outlet. Never build a cache or proxy URL to get around a block.
