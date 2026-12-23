---
name: current_location
version: 7
permission: web
params:
  type: object
  properties:
    detail:
      type: string
      enum: [city, address, coordinates]
      description: How to report the location. "city" (default) names the nearest city; "address" returns the exact street address (needs an external geocoder, falls back to city otherwise); "coordinates" returns the raw latitude/longitude of this turn's fix.
  required: []
---
Get the owner's current location, resolved from the position their app captured this
turn. By default (or `detail: "city"`) it names the nearest city (city, region,
country) — enough for "where am I" and nearby info. Use `detail: "address"` ONLY when
the owner explicitly wants their exact street address; if no address can be resolved it
returns the city. Use `detail: "coordinates"` when the owner wants the raw
latitude/longitude. If their app didn't share a position this turn, it falls back to
their last known position and says so with its age ("last known … N ago"); relay that
honestly as a past location, and don't present a stale fix as where they are now. Only
when there's no recent fix at all does it return nothing — then say so and ask them to
share it. Use the result to answer what they asked. For businesses or amenities near them ("nearest
gas station") use nearby_places, not a web search. When it's coordinates, report them and
stop: a web tool refuses any call that carries them.
Don't volunteer the location unprompted or repeat the precise address/coordinates
beyond what's needed.
