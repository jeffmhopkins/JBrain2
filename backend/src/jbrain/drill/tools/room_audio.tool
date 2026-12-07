---
name: room_audio
version: 1
permission: sensitive
params:
  type: object
  properties:
    room:
      type: string
      description: Which microphone — kitchen, living room, hallway, girls' bedrooms landing, garage, attic, patio, or all.
    since:
      type: string
      description: Optional. How far back to read, e.g. 10m or 1h. Without it, the last five minutes.
  required: [room]
---
Read what the house's microphones have transcribed. It is automatic speech-to-text, so it is
rough: words are misheard or dropped, slang and half-sentences come through as said, music and
TV get mixed in, and it can only guess who is speaking (Speaker 1, Speaker 2, sometimes a
guessed name with a question mark). Time-stamped, oldest first.
