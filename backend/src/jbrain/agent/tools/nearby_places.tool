---
name: nearby_places
version: 1
permission: web
params:
  type: object
  properties:
    what:
      type: string
      description: What to find, as a kind or a name. Kinds include "gas station", "coffee", "restaurant", "fast food", "pharmacy", "hospital", "urgent care", "atm", "grocery store", "convenience store", "hardware store", "hotel", "ev charger", "car repair", "park", "restroom". Anything else is searched as a business name (e.g. "Wawa", "Publix").
    radius_m:
      type: number
      description: Search radius in meters around the owner (default 5000, max 15000).
    limit:
      type: integer
      description: How many to return, nearest first (default 5, max 10).
  required: [what]
---
Find businesses and amenities near the owner, in one step: "nearest gas station",
"coffee near me", "is there a Publix close by". Uses this turn's position from their app
(or their last known one, and says so) and OpenStreetMap. Returns names, distance and
compass direction, street address and opening hours when mapped, and a directions link
for each. Use this instead of web_search, web_fetch or browse for anything "near me": map
and review sites block automated reading. Only a coarse search square of a few kilometres
leaves the box, never the owner's exact position. Distances are straight-line; say so if
the owner asks about driving time. If nothing is found, offer a wider radius.
