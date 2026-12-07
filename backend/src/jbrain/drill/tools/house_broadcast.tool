---
name: house_broadcast
version: 1
permission: web
params:
  type: object
  properties:
    text:
      type: string
      description: What to show and say, plain words, at most about 40 words.
    loud:
      type: boolean
      description: Ring the alarm tone first and play at full volume, waking anyone asleep (default false).
  required: [text]
---
Announce something to the whole house at once: every panel, speaker and TV shows it and speaks
it aloud, including the girls' panels in their rooms.
