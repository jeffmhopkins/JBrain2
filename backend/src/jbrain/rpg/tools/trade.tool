---
name: trade
version: 2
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
    local_broker:
      type: integer
      description: For goods and quote, optional. Hire a local broker for the price roll; the percent of the deal they take (DM+1 per 5%, per 10% on the black market, to +4).
    why:
      type: string
      description: What happens, in a few words.
  required:
  - action
  - why
---
Speculative trade with the ship's account. First call_for_check the dealer's Broker (Average,
8+; Streetwise for a black market supplier, Admin online at a TL8+ world), with no starport or
repeat DMs: the engine adds the starport's (Class A DM+6, B DM+4, C DM+2) and DM-1 for each
earlier search for a supplier (or a buyer) on that world this month, failed ones included. goods
then finds a supplier at that world and lists its goods, each with tons and a price per ton the
engine rolled; a failed check finds none. buy loads the players' choice and pays for it. At
another world, the same check then quote finds a buyer and their price for a lot, and sell takes
it there; if the players turn a price down, they may seek another supplier or buyer (a new
check) or carry the lot on. Never state a price the engine did not give.
