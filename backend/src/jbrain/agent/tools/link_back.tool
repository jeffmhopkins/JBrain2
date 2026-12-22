---
name: link_back
version: 1
permission: web
params:
  type: object
  properties:
    items:
      type: array
      description: >-
        Things this chat already has that the message asks for, by their find_artifacts keys
        (img:…, music:…, genvideo:…, doc:…, att:…), at most 6. Only what this chat or its helpers
        made, never the owner's upload and never something another chat lent this one.
      items:
        type: string
  required: [items]
examples:
  - {items: ["img:3f2a9c1e-0b7d-4c55-8e21-6a0f9d4b7c10"]}
---
Hand back, with your reply, things this chat already has, when the message from another chat asks
for them ("send me one picture of the pigs"). Only on a turn reading such a message. Each goes to
the chat that asked as a read-only link: it stays here, and that chat can look at it and use it,
a picture as a reference by its id. What you make on this turn goes back by itself; this is for
what was already here. Find the keys with find_artifacts first.
