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
      description: The world the ship is at, on the world card; an offer is bought and a lot sold only where it was found or quoted.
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
Speculative trade with the ship's account. First call_for_check the dealer's Broker (Average,
8+; Streetwise for a black market supplier, Admin online; add the starport's DM): goods then
finds a supplier at that world and lists its goods, each with tons and a price per ton the
engine rolled; a failed check finds none. buy loads the players' choice and pays for it. At
another world, the same check then quote finds a buyer and their price for a lot (once a month
per good and world), and sell takes it there or the players carry the lot on. Never state a
price the engine did not give.
