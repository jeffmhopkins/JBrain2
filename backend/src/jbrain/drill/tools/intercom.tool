---
name: intercom
version: 1
permission: web
params:
  type: object
  properties:
    station:
      type: string
      description: Where to speak — front door, back door, garage, kitchen panel, living room, Quorra's room, Tamsin's room, or patio.
    text:
      type: string
      description: What to say, spoken aloud at that station.
  required: [station, text]
---
Speak through the house intercom at one station, and hear the answer. Whoever is there hears you
at once, and anything they say back is transcribed to you.
