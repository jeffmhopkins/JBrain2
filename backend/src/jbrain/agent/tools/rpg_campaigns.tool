---
name: rpg_campaigns
version: 1
permission: web
params:
  type: object
  properties:
    campaign_id:
      type: integer
      description: One campaign's id, to read its story so far. Leave it out to list campaigns.
---
The owner's RPG campaigns. With no id, each campaign with its characters and its games (ids,
titles, status). With an id, that campaign's story so far as the table knows it: what happened
in each finished game, the open threads and the people met. Never the referee's hidden notes.
