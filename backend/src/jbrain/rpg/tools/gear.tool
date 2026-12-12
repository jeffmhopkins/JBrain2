---
name: gear
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: The Traveller whose gear changes.
    change:
      type: string
      description: gain (found, given, issued), buy, sell, lose (spent, broken, taken), or note (a comment on something they carry, in why).
    item:
      type: string
      description: The thing, named as the rules name it where they do (Autopistol, Vacc Suit).
    why:
      type: string
      description: How it happened, in a few words.
    qty:
      type: integer
      description: How many, 1 if left out.
    cost:
      type: integer
      description: For buy or sell, the credits paid or got in all. Left out, the rules' list price (half back on a sale).
  required:
  - seat
  - change
  - item
  - why
---
Record something a Traveller gains, buys, sells or loses, onto their gear log, as it happens.
A buy pays from their credits and fails if they cannot afford it; they cannot lose or sell what
they do not carry.
