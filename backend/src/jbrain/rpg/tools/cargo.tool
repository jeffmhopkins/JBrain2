---
name: cargo
version: 2
permission: read
params:
  type: object
  properties:
    action:
      type: string
      description: look (find who and what wants passage), take (load offers), or deliver (unload at a world and be paid).
    seat:
      type: string
      description: For look, the Traveller who searched; their Broker, Carouse or Streetwise check this scene gives the DM.
    world:
      type: string
      description: The world the ship is at (look and take) or has reached (deliver), on the world card.
    to:
      type: string
      description: For look, the destination world, on the world card.
    parsecs:
      type: integer
      description: For look, the jump distance to the destination, 1 to 6.
    late:
      type: boolean
      description: For deliver, true if the freight arrives later than promised; its pay is cut 1D+4 x 10%.
    offers:
      type: array
      items:
        type: string
      description: For take, the offer ids to load, such as ["o1", "o3"].
    why:
      type: string
      description: What happens, in a few words.
  required:
  - action
  - why
---
Passengers, freight and mail, paid into the ship's account. To look: first call_for_check the
searching Traveller's Broker, Carouse or Streetwise (Average, 8+), then cargo look with world,
to and parsecs; the engine rolls the traffic from its Effect and lists the offers with their ids.
Tell the players what is on offer and take the ones they accept (whole lots only). Passengers
need room: a stateroom each for high and middle, basic ones four to a spare stateroom or 2 t of
hold each, a ton of hold per high passenger's baggage, and a Steward level per ten high or
hundred middle passengers (hire stewards with upkeep). On arrival, deliver pays the fares,
freight and mail for that world. One look per route per week.
