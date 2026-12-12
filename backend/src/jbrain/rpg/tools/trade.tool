---
name: trade
version: 1
permission: read
params:
  type: object
  properties:
    action:
      type: string
      description: goods (find a supplier and its prices), buy (an offer), quote (a buyer's price for a lot in the hold), or sell (at the quoted price).
    seat:
      type: string
      description: For goods and quote, the Traveller doing the dealing; their Broker skill moves the price.
    world:
      type: string
      description: For goods and quote, the world the ship is at, on the world card.
    offer:
      type: string
      description: For buy, the offer id, such as o4.
    lot:
      type: string
      description: For quote and sell, the lot id in the hold, such as c2.
    tons:
      type: integer
      description: For buy and sell, how many tons; all of it if left out.
    why:
      type: string
      description: What happens, in a few words.
  required:
  - action
  - why
---
Speculative trade with the ship's account. goods finds a supplier at a world: the engine lists
the goods its trade codes make, each with tons and a price per ton it rolled. buy loads the
players' choice and pays for it. At another world, quote asks a buyer's price for a lot (once
per lot per world), and sell takes it or the players carry the lot on. Never state a price the
engine did not give.
