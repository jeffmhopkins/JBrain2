---
name: salvo_impact
version: 1
permission: read
params:
  type: object
  properties:
    salvo:
      type: string
      description: The salvo's id from the fight list, such as m3.
  required:
  - salvo
---
A missile salvo strikes, once it is due: at once when launched at Medium range or nearer, or
when its rounds in flight run out. First give the target's crew their countermeasures
(ship_action point_defence with a turret laser, jam_missiles from the sensors). The engine rolls
2D with DM+1 a missile left (no Gunner skill), the Smart DM, DM-6 for a Distant launch, a boon
if the launcher holds a sensor lock, and the target's evasion. A hit deals one missile's damage
less armor, times the Effect. space_round refuses while a salvo is due.
