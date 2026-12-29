---
name: bot_say
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    text:
      type: string
      description: One short line, at most 200 characters.
  required: [text]
---
Say one line in the world's chat, which every player reads. Keep it short and about
the game. At most 5 lines a goal, one every 10 seconds, and never a command.
